r"""turned_boxes: the boxes that \resizebox, \scalebox, \reflectbox and \rotatebox changed, told by their sizes alone
(docs/adr/0107-lines-by-reading-order.md D7).

The records here are made as LaTeX's graphics makes them: around what is changed stands a box of the size it has on the
page, and what is in it is recorded as it was before.

Run: uv run pytest -q src/limn/platform/tests/test_turned_boxes.py
"""

import math
import time

import pytest
from hypothesis import assume, given, strategies as st

from limn.platform.page_nodes import Kind, Node, PageRecord
from limn.platform.turned_boxes import Area, Turned, turned_boxes

from helpers_cpu import cpu_budget

LEFT, BASE = 100.0, 300.0  # where the changed box starts on the page, and its baseline


class Page:
    """A page's record while it is made."""

    def __init__(self) -> None:
        """A page with its outermost box alone."""
        self.nodes: list[Node] = []
        self.sheet: Node = self.box(None, 0.0, 700.0, 600.0, 700.0, 0.0, kind="[")

    def box(self, parent: Node | None, h: float, v: float, w: float, up: float, down: float, kind: Kind = "(") -> Node:
        """A box in parent at (h, v), w wide, up above its baseline and down below."""
        node = Node(kind, 1, 5, h, v, w, up, down, len(self.nodes), parent)
        self.nodes.append(node)
        if parent is not None:
            parent.kids.append(node)
        return node

    def turned(self) -> dict[int, Turned]:
        """The boxes of the page that were changed."""
        return turned_boxes(PageRecord(tuple(self.nodes), {1: "/copy/main.tex"}))


def scaled(across: float, along: float) -> Turned | None:
    r"""What is told of a text 60 wide, 8 above its baseline and 3 below, made `across` as wide and `along` as high as
    \scalebox does; a negative width mirrors it."""
    page = Page()
    start = LEFT if across > 0 else LEFT - across * 60
    outer = page.box(page.sheet, LEFT, BASE, abs(across) * 60, 8 * along, 3 * along)
    lap = page.box(outer, start, BASE, 0.0, 8.0, 3.0)
    held = page.box(lap, start, BASE, 60.0, 8.0, 3.0)
    return page.turned().get(held.at)


def corners(angle: float, width: float, up: float, down: float) -> tuple[list[float], list[float]]:
    """Where the corners of a text stand from its start once it is turned by angle, y down as on a page."""
    cosine, sine = math.cos(angle), math.sin(angle)
    ends = [(x, y) for x in (0.0, width) for y in (-up, down)]
    return [x * cosine + y * sine for x, y in ends], [y * cosine - x * sine for x, y in ends]


def rotated(degrees: float, width: float, up: float, down: float) -> tuple[Turned | None, float, float]:
    r"""What is told of a text turned as \rotatebox turns it, about the start of its baseline, and where that start is."""
    across, along = corners(math.radians(degrees), width, up, down)
    start, base = LEFT - min(across), BASE
    page = Page()
    outer = page.box(page.sheet, LEFT, base, max(across) - min(across), -min(along), max(along))
    held = page.box(outer, start, base, width, up, down)
    return page.turned().get(held.at), start, base


@pytest.mark.parametrize(("across", "along"), [(0.5, 0.5), (2.0, 2.0), (0.7, 1.4), (-1.0, 1.0), (-0.5, 0.5)])
def test_a_word_of_a_box_made_larger_smaller_or_mirrored_is_found_where_the_record_has_it(across, along):
    """The change is that of the two sizes, and an area on the page is put back where the text stood without it."""
    turned = scaled(across, along)
    assert turned is not None
    start = LEFT if across > 0 else LEFT - across * 60
    left, right = sorted((start + across * 10, start + across * 20))
    back = turned.undone(Area(left, BASE - 6 * along, right, BASE + 2 * along))
    assert (back.left, back.top, back.right, back.bottom) == pytest.approx((start + 10, BASE - 6, start + 20, BASE + 2))
    assert turned.size == pytest.approx(abs(across) * along)


def test_a_box_of_its_own_size_is_not_changed():
    r"""An \mbox, an \rlap and a \makebox of another width hold their text as it stands."""
    assert scaled(1.0, 1.0) is None
    assert scaled(1.5, 1.0) is None  # \makebox gives a width and no height
    page = Page()
    outer = page.box(page.sheet, LEFT, BASE, 60.0, 8.0, 3.0)
    page.box(outer, LEFT, BASE, 60.0, 8.0, 3.0)
    assert page.turned() == {}


@pytest.mark.parametrize(
    ("up", "down", "start"),
    [(16.0, 3.0, LEFT), (13.0, 9.0, LEFT), (16.0, 6.0, LEFT + 30)],
    ids=["its depth stayed", "it was raised too", "its text starts in the middle"],
)
def test_a_box_that_no_change_of_size_explains_is_left_as_it_is(up, down, start):
    """The height, the depth and the start of the text all have to be those of one change."""
    page = Page()
    outer = page.box(page.sheet, LEFT, BASE, 120.0, up, down)
    lap = page.box(outer, start, BASE, 0.0, 8.0, 3.0)
    page.box(lap, start, BASE, 60.0, 8.0, 3.0)
    assert page.turned() == {}


def test_a_changed_box_holds_the_words_whose_middle_is_in_it():
    """The box as it stands on the page, not as the record has its text."""
    turned = scaled(2.0, 2.0)
    assert turned is not None
    assert turned.holds(Area(LEFT + 100, BASE - 15, LEFT + 118, BASE + 5))
    assert not turned.holds(Area(LEFT + 100, BASE - 40, LEFT + 118, BASE - 20))
    assert not turned.holds(Area(LEFT + 100, BASE + 8, LEFT + 118, BASE + 20))
    assert not turned.holds(Area(LEFT - 30, BASE - 15, LEFT - 2, BASE + 5))
    assert not turned.holds(Area(LEFT + 115, BASE - 15, LEFT + 135, BASE + 5))


def test_a_turned_text_that_is_longer_than_its_box_is_measured_by_its_text():
    r"""\rotatebox{90}{\makebox[0pt][l]{text}}: the box in between has no width, what it holds has."""
    page = Page()
    outer = page.box(page.sheet, LEFT, BASE, 11.0, 60.0, 0.0)
    held = page.box(outer, LEFT + 8, BASE, 1.0, 8.0, 3.0)
    page.box(held, LEFT + 8, BASE, 60.0, 8.0, 3.0)
    turned = page.turned().get(held.at)
    assert turned is not None and (turned.xx, turned.xy) == pytest.approx((0, 1), abs=0.01)


def test_a_text_in_thousands_of_boxes_one_in_the_other_is_measured_quickly():
    """Each box is looked at once, however deep it lies: no stack of calls ends the answer, and no box is measured again
    for each one around it."""
    page = Page()
    outer = page.box(page.sheet, LEFT, BASE, 11.0, 60.0, 0.0)
    held = box = page.box(outer, LEFT + 8, BASE, 1.0, 8.0, 3.0)
    for _ in range(6_000):
        box = page.box(box, LEFT + 8, BASE, 1.0, 8.0, 3.0)
    page.box(box, LEFT + 8, BASE, 60.0, 8.0, 3.0)
    begun = time.process_time()
    turned = page.turned().get(held.at)
    assert time.process_time() - begun < cpu_budget(0.6)
    assert turned is not None and (turned.xx, turned.xy) == pytest.approx((0, 1), abs=0.01)


@given(
    degrees=st.floats(min_value=-180, max_value=180),
    width=st.floats(min_value=20, max_value=400),
    up=st.floats(min_value=4, max_value=12),
    down=st.floats(min_value=0, max_value=5),
    along=st.floats(min_value=0, max_value=1),
)
def test_a_text_turned_by_any_angle_is_turned_back(degrees, width, up, down, along):
    """Whatever the angle, the middle of a word on the page is that of the word in the record, but for a turn so small
    that every word is still on its row."""
    assume(up + down < width / 2)
    turned, start, base = rotated(degrees, width, up, down)
    if turned is None:
        assert abs(math.sin(math.radians(degrees))) < 0.1 and math.cos(math.radians(degrees)) > 0
        return
    angle, x = math.radians(degrees), along * width
    h, v = start + x * math.cos(angle), base - x * math.sin(angle)
    back = turned.undone(Area(h, v, h, v))
    assert (back.left, back.top) == pytest.approx((start + x, base), abs=1.0)
    assert turned.size == pytest.approx(1.0, abs=0.02)


def test_a_box_around_a_row_with_text_of_its_own_is_not_taken_for_a_turned_one():
    """Two boxes side by side, or a box beside a formula, are an ordinary row whatever its size is."""
    page = Page()
    row = page.box(page.sheet, LEFT, BASE, 40.0, 40.0, 0.0)
    page.box(row, LEFT, BASE, 40.0, 8.0, 0.0)
    page.box(row, LEFT + 20, BASE, 10.0, 8.0, 0.0)
    assert page.turned() == {}
    page = Page()
    row = page.box(page.sheet, LEFT, BASE, 8.0, 40.0, 0.0)
    page.box(row, LEFT + 8, BASE, 40.0, 8.0, 0.0)
    assert len(page.turned()) == 1  # a text turned upright,
    page.box(row, LEFT, BASE, 0.0, 0.0, 0.0, kind="$")
    assert page.turned() == {}  # but not with a formula beside it
