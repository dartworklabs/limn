"""The boxes of a page that LaTeX's graphics made larger, smaller or turned, such as a \\resizebox and a \\rotatebox
(docs/adr/0107-lines-by-reading-order.md), and those that Japanese text is set down the page in. SyncTeX does not see the
change: what such a box holds is recorded as it was before it. Only the size of the box around it is that of the page, and
the two sizes tell the change."""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace

from limn.platform.page_nodes import Node, PageRecord

DEPTH_MAX = 6  # boxes there are at most around what was changed, one in the other
SIZE_MIN = 0.5  # points a box is at least to have a size of its own
NEAR = 1.0  # points two sizes that are the same differ at most
SAME_SCALE = 0.03  # the scales told by the two sides of a box differ at most, as a share
EXACT = 0.2  # points the sides that a turn tells differ from those of its box at most
SQUARE = 0.01  # the squares of a turn's sine and cosine are together 1, more or less
INCH = 72.0  # points TeX's zero stands from the page's left and top edges
SINE_MIN = 0.08  # a turn by less moves no word off its row; the box may as well have been raised a little


@dataclass(frozen=True, slots=True)
class Area:
    """A box on the page: its edges in points from the page's top left."""

    left: float
    top: float
    right: float
    bottom: float


@dataclass(frozen=True, slots=True)
class Turned:
    """A box whose text was changed. `box`: the box around it, as it stands on the page; `held`: the box that holds the
    text, whose start on its baseline is where the change leaves it; what stands (x, y) from there by the record, y down,
    stands (xx * x + xy * y, yx * x + yy * y) from there on the page. `begin`: where on the page that start is, None where it
    is recorded."""

    box: Node
    held: Node
    xx: float
    xy: float
    yx: float
    yy: float
    begin: tuple[float, float] | None = None

    @property
    def size(self) -> float:
        """How many times as large as recorded an area is on the page."""
        return abs(self.xx * self.yy - self.xy * self.yx)

    def holds(self, area: Area) -> bool:
        """Whether the middle of area is in the box."""
        x, y = (area.left + area.right) / 2, (area.top + area.bottom) / 2
        box = self.box
        return box.h <= x <= box.h + box.w and box.v - box.up <= y <= box.v + box.down

    def undone(self, area: Area) -> Area:
        """Where area would be had the text not been changed."""
        size = self.xx * self.yy - self.xy * self.yx
        left, top = self.begin or (self.held.h, self.held.v)
        corners: list[tuple[float, float]] = []
        for right in (area.left, area.right):
            for down in (area.top, area.bottom):
                x, y = right - left, down - top
                corners.append(((self.yy * x - self.xy * y) / size, (self.xx * y - self.yx * x) / size))
        across, along = [x for x, _ in corners], [y for _, y in corners]
        h, v = self.held.h, self.held.v
        return Area(h + min(across), v + min(along), h + max(across), v + max(along))


def _only_box(box: Node) -> Node | None:
    """The one box that box holds, None when it holds none, several or text of its own."""
    boxes = [kid for kid in box.kids if kid.is_box]
    alone = len(boxes) == 1 and all(kid.is_box or kid.kind in ("k", "g") for kid in box.kids)
    return boxes[0] if alone and boxes[0].kind == "(" else None


def _chain(box: Node) -> Iterator[tuple[Node, Node]]:
    """The boxes one in the other that box holds, each with the one around it."""
    for _ in range(DEPTH_MAX):
        held = _only_box(box)
        if held is None:
            return
        yield box, held
        box = held


def _ends(record: PageRecord) -> dict[int, float]:
    """Where the text of each box of a page ends, whatever width the box was given, by the box's number. The record has a
    box before what is in it, so that this is told for the innermost first."""
    ends: dict[int, float] = {}
    for box in reversed(record.nodes):
        if box.is_box:
            ends[box.at] = max([box.h + box.w, *(ends.get(kid.at, kid.h) for kid in box.kids)])
    return ends


def _scaled(box: Node, around: Node, held: Node) -> Turned | None:
    """The change of a box made larger or smaller, or its mirror image, None when it is none: the text's own box, which
    keeps its width, stands in one of no width (\\rlap)."""
    if around.w > SIZE_MIN or held.w <= SIZE_MIN or held.up + held.down <= SIZE_MIN or abs(held.v - box.v) > NEAR:
        return None
    across, along = box.w / held.w, (box.up + box.down) / (held.up + held.down)
    if abs(box.up - along * held.up) > NEAR or abs(box.down - along * held.down) > NEAR or not along:
        return None
    alike = abs(across - along) <= SAME_SCALE * max(across, along)
    if not alike and (abs(along - 1) <= SAME_SCALE or min(held.up, held.down) <= SIZE_MIN):
        return None  # a box that was only given a width
    if abs(held.h - box.h) <= NEAR:
        return None if alike and abs(along - 1) <= SAME_SCALE else Turned(box, held, across, 0.0, 0.0, along)
    return Turned(box, held, -across, 0.0, 0.0, along) if abs(held.h - box.h - box.w) <= NEAR else None


def _rotated(box: Node, held: Node, end: float) -> Turned | None:
    """The change of a box that was turned, None when no turn of what held holds, whose text ends at end, fills box. The
    four corners of the text are in box: a turn by an angle of each quarter gives two sides of box by the text's width,
    which tell the angle, and two by its height and depth, which must be as told."""
    width, up, down = end - held.h, held.up, held.down
    left, right = held.h - box.h, box.h + box.w - held.h
    above, below = held.v - (box.v - box.up), box.v + box.down - held.v
    size = width * width - up * down
    if width <= SIZE_MIN or up + down <= SIZE_MIN or size <= 0:
        return None
    found: list[tuple[float, Turned]] = []
    # By quarter: the side the text runs to and the one it rises to, the two others, and what of its height is on each.
    for along, rise, back, sink, one, other, cos_sign, sin_sign in (
        (right, above, left, below, down, up, 1, 1),
        (left, above, right, below, up, down, -1, 1),
        (left, below, right, above, down, up, -1, -1),
        (right, below, left, above, up, down, 1, -1),
    ):
        cosine, sine = (width * along - one * rise) / size, (width * rise - other * along) / size
        off = max(abs(back - other * sine), abs(sink - one * cosine))
        if off > EXACT or min(sine, cosine) < -SQUARE or abs(sine * sine + cosine * cosine - 1) > SQUARE:
            continue
        cosine, sine = cos_sign * cosine, sin_sign * sine
        found.append((off, Turned(box, held, cosine, sine, -sine, cosine)))
    best = min(found, key=lambda each: each[0])[1] if found else None
    return None if best is None or (best.xx > 0 and abs(best.xy) < SINE_MIN) else best  # or it is as it stands


def _turned(box: Node, ends: Mapping[int, float]) -> Turned | None:
    """The change that box was made for, None for any other box. ends: where the text of each box ends (_ends)."""
    if box.kind != "(" or box.w <= SIZE_MIN or box.up + box.down <= SIZE_MIN:
        return None
    for around, held in _chain(box):
        if (found := _scaled(box, around, held) or _rotated(box, held, ends[held.at])) is not None:
            return found
        if held.w > SIZE_MIN and abs(held.w - box.w) <= NEAR:
            return None  # an ordinary box
    return None


def _lies_in(held: Node, box: Node) -> bool:
    """Whether held is recorded where box is, wholly in it, as what an ordinary box holds."""
    across = box.h - EXACT <= held.h and held.h + held.w <= box.h + box.w + EXACT
    return across and box.v - box.up - EXACT <= held.v - held.up and held.v + held.down <= box.v + box.down + EXACT


def _set_down(box: Node) -> Turned | None:
    """The change of a column that is set from the top of the page down, the next one to the left of it, None for any other
    box: what it holds is recorded as rows of a text as wide as the page is high. LuaTeX puts such a text in a box of the
    other two sizes at one place, and records that place as high above the page as the box is wide; pTeX records it as it
    turned the page, as far from its zero down as it is from there to the left. What lies in its box by the record was
    not turned."""
    if box.kind != "[" or box.w <= SIZE_MIN:
        return None
    for held in box.kids:
        if held.kind != "[" or held.w <= SIZE_MIN or abs(held.up + held.down - box.w) > EXACT:
            continue
        alone = len(box.kids) == 1 and abs(held.w - box.up - box.down) <= EXACT and abs(held.h - box.h) <= EXACT
        if alone and abs(held.v - box.v + box.w) <= EXACT:
            begin = box.h + box.w, box.v
        elif abs(held.v - INCH - (INCH - box.h)) <= EXACT and not _lies_in(held, box):
            begin = box.h, held.h
        else:
            continue
        page = replace(box, v=begin[1] + held.w, up=held.w, down=0.0, late=False)
        return Turned(page, held, 0.0, -1.0, 1.0, 0.0, begin)
    return None


def turned_boxes(record: PageRecord) -> dict[int, Turned]:
    """The changed boxes of a page by the number (Node.at) of the box that holds the text of each."""
    ends = _ends(record)
    found = (_turned(node, ends) or _set_down(node) for node in record.nodes)
    return {turned.held.at: turned for turned in found if turned is not None}
