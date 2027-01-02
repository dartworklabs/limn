"""Page rotation and a page's crop box preserve rectangles between the physical and displayed top-left coordinate
systems."""

from dataclasses import replace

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


@pytest.mark.parametrize(("angle", "cut"), [(0, (30, 80)), (90, (15, 30)), (180, (20, 15)), (270, (80, 20))])
def test_a_crop_box_moves_the_displayed_page_and_not_the_manuscript_under_it(angle, cut, tmp_path, monkeypatch):
    """The same drag on the page cropped by another width on every side, and on the whole page, has one source. That
    holds in the paper and in a body pdflscape turned, and what is cut off is counted from the displayed left and top."""
    pdf = tmp_path / "page.pdf"
    pdf.write_bytes(b"%PDF-1.5")
    monkeypatch.setattr(source, "synctex_edit", lambda *_: None)
    cache = source.PageGeometryCache()
    report = f"Page    1 rot:   {angle}\nPage    1 MediaBox: 10 20 410 520\nPage    1 CropBox: 40 35 390 440\n"
    cache.remember(pdf, report.encode())
    geometry = cache.read(pdf)
    assert geometry is not None
    cropped, whole = geometry(1), TurnedPage(PageFrame(400, 500, angle))
    assert cropped is not None
    assert cropped.cut == cut
    left, top = cut
    drags = [(x, y, x + 40, y + 12) for x in range(0, 330, 30) for y in range(0, 330, 30)]
    body = (100.0, 120.0, 300.0, 200.0)
    for turned in (None, body) if angle == 90 else (None,):
        cropped, whole = replace(cropped, body=turned), replace(whole, body=turned)
        sources = [cropped.source_rect(*drag) for drag in drags]
        assert sources == [whole.source_rect(x0 + left, y0 + top, x1 + left, y1 + top) for x0, y0, x1, y1 in drags]
        # A line of the turned body is level again; one of the paper stands upright on the displayed page.
        level = [x1 - x0 > y1 - y0 for x0, y0, x1, y1 in sources]
        assert any(level) == (turned is not None or angle in (0, 180))
        assert not all(level) or angle in (0, 180)


def test_a_page_whose_crop_box_is_its_whole_paper_needs_no_geometry(tmp_path):
    """An ordinary upright PDF starts no further tool: pdfinfo prints the CropBox of every page, cropped or not."""
    pdf = tmp_path / "page.pdf"
    pdf.write_bytes(b"%PDF-1.5")
    cache = source.PageGeometryCache()
    cache.remember(pdf, b"Page    1 rot:   0\nPage    1 MediaBox: 0 0 400 500\nPage    1 CropBox: 0 0 400 500\n")
    assert cache.read(pdf) is None
