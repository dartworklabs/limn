"""Page rotation preserves rectangles between the physical and displayed top-left coordinate systems."""

import pytest
from hypothesis import given, strategies as st

from limn.pins.location import source
from limn.pins.location.rotation_values import PageFrame, TurnedPage


@pytest.mark.parametrize(
    ("angle", "display"),
    [(0, (20, 30, 40, 10)), (90, (260, 20, 10, 40)), (180, (140, 260, 40, 10)), (270, (30, 140, 10, 40))],
)
def test_rectangle_turns_clockwise_about_the_page(angle, display):
    """A nonsquare page and off-centre rectangle distinguish all four turns and both dimensions."""
    assert PageFrame(200, 300, angle).display((20, 30, 40, 10)) == display


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@given(st.lists(st.integers(0, 1200), min_size=4, max_size=4))
def test_projected_rectangle_returns_to_its_source(angle, coordinates):
    """Mapping both corners back recovers the source, including point picks and picks along a page edge."""
    x0, x1 = sorted(coordinates[:2])
    y0, y1 = sorted(coordinates[2:])
    paper = PageFrame(1200, 1600, angle)
    x, y, w, h = paper.display((x0, y0, x1 - x0, y1 - y0))
    assert TurnedPage(paper).source_rect(x, y, x + w, y + h) == (x0, y0, x1, y1)


@pytest.mark.parametrize("angle", [90, 180, 270])
def test_rendered_page_is_the_pivot_for_marks_and_inverse_picks(angle, tmp_path):
    """Rounding the two raster edges by different amounts must not move the mark on a turn."""
    pdf = tmp_path / "page.pdf"
    size = (593.28, 817.92)
    display = size[::-1] if angle in (90, 270) else size
    paper = TurnedPage(PageFrame(593.25, 817.65, angle))
    box = (1, 42.0, 130.0, 120.0, 12.0)

    def mark(dimensions, geometry):
        return source.boxes_for_range(
            pdf, "main.tex", None, ["A paragraph."], 1, 1, [dimensions], 8, view=lambda *_: [box], geometry=geometry
        )[0][1]

    upright = mark(size, None)
    expected = PageFrame(1, 1, angle).display(upright)
    actual = mark(display, lambda _: paper)
    assert actual == pytest.approx(expected)
    x, y, w, h = expected
    width, height = display
    rendered = source.rendered_turn(lambda _: paper, 1, display)
    assert rendered is not None
    original = rendered.source_rect(x * width, y * height, (x + w) * width, (y + h) * height)
    left, top, span, depth = upright
    assert original == pytest.approx((left * size[0], top * size[1], (left + span) * size[0], (top + depth) * size[1]))
