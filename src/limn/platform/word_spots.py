"""Where each word of a page stands in the page's record: the row of boxes, kerns and glues it is printed in, and the two of
them it stands between (docs/adr/0107-lines-by-reading-order.md)."""

from bisect import bisect_left, bisect_right
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from itertools import product

from limn.platform.page_nodes import Node, OnPage, PageRecord
from limn.platform.read_windows import size_of
from limn.platform.turned_boxes import Area, Turned, turned_boxes

REACH = 0.7  # points a word may stand out of the box it is in: a rounded edge, a letter's overhang
EDGE = 2.0  # points the kids around a word are from its two edges, at most, where the row is the word's own
SPACE_MIN = 1.5  # points a kern is wide at least that no word stands over: a space of XeTeX, a move to the side
MOVED_SHARE = (
    0.2  # of the words of a column, how many must not fit the rows they are over for the column to be a moved one
)
LEVEL_GAP = 1.0  # points between the baselines of two rows, at least; nearer ones are at one level


@dataclass(frozen=True, slots=True)
class _Row:
    """A row of text of the record: its box, where what it holds begins and ends across the page, and how deep it is."""

    box: Node
    left: float
    right: float
    depth: int


@dataclass(slots=True)
class _Sheet:
    """What was set to one scale and direction: the page, or what a changed box of it holds. `rows` are its horizontal boxes
    that hold more than boxes, by their baselines; `boxes` all that may tell of a word; `inner` the changed boxes in it."""

    turned: Turned | None = None
    rows: list[_Row] = field(default_factory=list)
    baselines: list[float] = field(default_factory=list)
    boxes: list[Node] = field(default_factory=list)
    inner: list["_Sheet"] = field(default_factory=list)
    lies_under: bool = False  # whether TeX made it, or a sheet it is on, as it put the page out

    def under(self, area: Area, size: float = 1.0) -> Iterator[tuple["_Sheet", Area, float]]:
        """This sheet and those in it that an area of the page may be on: the area as each records it, and how many times
        as large what it records is on the page."""
        left = [(self, area, size)]  # what is still to be told, the first of it last
        while left:
            sheet, seen, larger = left.pop()
            yield sheet, seen, larger
            left += [
                (inner, turned.undone(seen), larger * turned.size)
                for inner in reversed(sheet.inner)
                if (turned := inner.turned) is not None and turned.holds(seen)
            ]


def _page_sheet(record: PageRecord) -> _Sheet:
    """The sheet of a page."""
    page, turned = _Sheet(), turned_boxes(record)
    sheets: dict[int, _Sheet] = {}
    depths: dict[int, int] = {}
    for node in record.nodes:
        above = None if node.parent is None else node.parent.at
        sheet = page if above is None else sheets[above]
        depths[node.at] = depth = 0 if above is None else depths[above] + 1
        if node.at in turned:
            change = turned[node.at]
            sheet.inner.append(inner := _Sheet(change, lies_under=sheet.lies_under or change.box.late))
            sheet = inner
        sheets[node.at] = sheet
        if node.is_box and not node.late:
            sheet.boxes.append(node)
        if node.kind != "(" or not any(kid.kind in ("k", "g", "$", "x") for kid in node.kids):
            continue
        edges = [node.h, node.h + node.w]
        for kid in node.kids:
            edges += (kid.h, kid.h + kid.w) if kid.is_box else (kid.h,)
        sheet.rows.append(_Row(node, min(edges), max(edges), depth))
    for sheet in {id(sheet): sheet for sheet in sheets.values()}.values():
        sheet.rows.sort(key=lambda row: row.box.v)
        sheet.baselines = [row.box.v for row in sheet.rows]
    return page


@dataclass(frozen=True, slots=True)
class Spot:
    """Where a word stands in the record: a row, and the numbers of the kids of it that the word stands between, -1 and the
    number of kids where there is none. `gap`: how far, in points, those two are from the word's edges. `fits`: no space
    of the row stands within the word; one does when the row is another text's. `left`: where the word begins, as the
    row's box is recorded."""

    row: Node
    before: int
    after: int
    gap: float
    fits: bool
    left: float

    @property
    def at(self) -> int:
        """The place in the record's order that the word stands after: the last of what the kid before it holds."""
        if self.before < 0:
            return self.row.at
        kid = self.row.kids[self.before]
        return kid.at + size_of(kid) - 1


def _spots(row: Node, left: float, right: float) -> Iterator[Spot]:
    """The places in row that a word from left to right can stand at: where the row passes the word's two edges. A row that
    goes back over itself passes them more than once. A wide kern may lie under a word's end, whose last letter leans out,
    but not under half of it."""
    before, gap = -1, abs(row.h - left)
    passed, fits = False, True
    middle = (left + right) / 2
    for index, kid in enumerate(row.kids):
        kern = kid.kind == "k"
        begins = kid.h - kid.w if kern else kid.h
        ends = kid.h + kid.w if kid.is_box else kid.h
        if ends <= left + REACH or (kern and begins < left and ends <= middle):
            before, gap, passed, fits = index, max(left - ends, 0.0), False, True
        elif begins < right - REACH and not (kern and ends > right and begins >= middle):
            fits = fits and not (kern and kid.w > SPACE_MIN)
        elif not passed:
            yield Spot(row, before, index, gap + max(begins - right, 0.0), fits, left)
            passed = True
    if not passed:
        yield Spot(row, before, len(row.kids), gap + max(row.h + row.w - right, 0.0), fits, left)


def _spot_of(area: Area, page: _Sheet) -> Spot | None:
    """Where the word at area stands: in a row whose baseline runs under it and that reaches over it, or over its middle
    where none reaches over the whole of it (a row too full for its width). Of several, one whose kids end at the word's
    edges, and of those the innermost: a row laid under another for its colour has none there. Where two rows beside each
    other hold it alike, they were moved after TeX set them and SyncTeX has them at one place: somewhere in the box around
    both. What was put on the page with it, such as the word DRAFT across it, holds only what nothing else does."""
    levels: tuple[list[tuple[Area, list[_Row]]], ...] = ([], [])
    for sheet, seen, _ in page.under(area):
        low = bisect_left(sheet.baselines, seen.top + 0.35 * (seen.bottom - seen.top))
        rows = sheet.rows[low : bisect_right(sheet.baselines, seen.bottom + 0.5)]
        levels[sheet.lies_under].append((seen, rows))
    for level, whole in product(levels, (True, False)):
        spots = sorted(
            (
                ((not spot.fits, spot.gap > EDGE, -row.depth, spot.gap), number, spot)
                for number, (seen, rows) in enumerate(level)
                for row in rows
                if _is_over(row, seen, whole=whole)
                for spot in _spots(row.box, seen.left, seen.right)
            ),
            key=lambda found: found[0],
        )
        if spots:
            (key, sheet_number, best), *others = spots
            inside = boxes_around(best.row)
            alike = [
                spot.row
                for other, number, spot in others
                if other[:2] == key[:2]
                and number == sheet_number
                and abs(spot.row.v - best.row.v) < LEVEL_GAP
                and (spot.row.tag, spot.row.line) != (best.row.tag, best.row.line)
                and spot.row not in inside
            ]
            around = [box for box in inside if all(box in boxes_around(row) for row in alike)]
            beside = [row for row in alike if best.row not in boxes_around(row)]
            if beside and around and not around[0].late:
                return Spot(around[0], -1, len(around[0].kids), 0.0, fits=False, left=best.left)
            return best
    return None


def _is_over(row: _Row, area: Area, *, whole: bool) -> bool:
    """Whether row reaches over the whole of area, or else over its middle."""
    middle = (area.left + area.right) / 2
    left, right = (area.left, area.right) if whole else (middle, middle)
    return row.left - REACH <= left and right <= row.right + REACH


def boxes_around(row: Node) -> list[Node]:
    """row and the boxes it is in, the innermost first."""
    out = [row]
    while out[-1].parent is not None:
        out.append(out[-1].parent)
    return out


def _box_over(area: Area, page: _Sheet) -> Node | None:
    """The smallest box on the page that the middle of area is in: the drawing a label is moved into place in, which
    SyncTeX does not see."""
    over: list[tuple[float, Node]] = []
    for sheet, seen, size in page.under(area):
        x, y = (seen.left + seen.right) / 2, (seen.top + seen.bottom) / 2
        over += (
            (size * box.w * (box.up + box.down), box)
            for box in sheet.boxes
            if box.h <= x <= box.h + box.w and box.v - box.up <= y <= box.v + box.down
        )
    return min(over, key=lambda found: found[0])[1] if over else None


def _column_of(row: Node) -> Node | None:
    """The innermost column that row stands in and that TeX did not make to put the page out."""
    box = row.parent
    while box is not None and box.kind != "[":
        box = box.parent
    return None if box is None or box.late else box


def spotted(words: Sequence[OnPage], record: PageRecord) -> list[Spot | None]:
    """Where each of words stands. A word that no row holds, or whose rows were moved after TeX set them (a coloured box,
    a drawing: SyncTeX does not see that move), stands somewhere in the box around it."""
    page = _page_sheet(record)
    areas = [Area(word.left, word.top, word.right, word.bottom) for word in words]
    spots = [_spot_of(area, page) for area in areas]
    held: dict[int, list[bool]] = {}
    columns = [None if spot is None else _column_of(spot.row) for spot in spots]
    for spot, column in zip(spots, columns, strict=True):
        if spot is not None and column is not None:
            held.setdefault(column.at, []).append(spot.fits)
    moved = {at for at, fits in held.items() if fits.count(False) >= MOVED_SHARE * len(fits)}
    for index, (area, column) in enumerate(zip(areas, columns, strict=True)):
        box = _box_over(area, page) if spots[index] is None else column
        if box is not None and (spots[index] is None or box.at in moved):
            spots[index] = Spot(box, -1, len(box.kids), 0.0, fits=False, left=area.left)
    return spots
