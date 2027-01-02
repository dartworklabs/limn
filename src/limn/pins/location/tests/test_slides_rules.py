"""slides_rules: the overlays a range of lines prints on, by the lines a deck's pages left at, and its boxes on each.

Run: uv run pytest -q src/limn/pins/location/tests/test_slides_rules.py
"""

from dataclasses import dataclass

import pytest

from limn.pins.location.slides_rules import BLOCKS_MAX, SLIDES_MAX, slide_blocks, slides_of
from limn.pins.location.tex_blocks import again_lines
from limn.platform.page_nodes import WordLines

MAIN, PART = "/copy/main.tex", "/copy/part.tex"
# A title page, a frame of three overlays that ends on line 20, one page read in another file, a frame that ends on line
# 40, a page whose line is not known, and the first frame shown again on line 60.
LEFT = {1: (MAIN, 5), 2: (MAIN, 20), 3: (MAIN, 20), 4: (MAIN, 20), 5: (PART, 9), 6: (MAIN, 40), 8: (MAIN, 60)}


@pytest.mark.parametrize(
    ("lo", "hi", "pages"),
    [
        (3, 3, [1]),
        (12, 13, [2, 3, 4]),
        (20, 20, [2, 3, 4]),  # the line the frame ends on
        (21, 22, [6]),
        (12, 30, [2, 3, 4, 6]),  # a range over two frames
        (41, 41, [7, 8]),  # a page of no known line is taken where it stands
        (61, 70, []),
    ],
)
def test_a_range_prints_on_the_overlays_of_its_frame(lo, hi, pages):
    """The pages from the first that left after the range was read to the last of the frame its end is in."""
    assert slides_of(LEFT, [0], {MAIN}, lo, hi, 8) == pages


def test_a_frame_shown_again_prints_there_too():
    """\\againframe leaves its pages at its own line."""
    assert slides_of(LEFT, [0], {MAIN}, 12, 13, 8, {60}) == [2, 3, 4, 8]


def test_a_file_read_inside_a_frame_prints_on_that_frames_pages():
    """No page leaves at a line of a drawing's file: its pages are the first to leave after it was opened."""
    assert slides_of(LEFT, [1], {"/copy/drawing.tex"}, 1, 9, 8) == [2, 3, 4]
    assert slides_of(LEFT, [1, 5], {"/copy/drawing.tex"}, 1, 9, 8) == [2, 3, 4, 6]
    assert slides_of(LEFT, [8], {"/copy/drawing.tex"}, 1, 9, 8) == []


def test_a_frame_of_very_many_overlays_is_read_in_part():
    """The first SLIDES_MAX pages, so one mark never reads a whole book of slides."""
    left = {page: (MAIN, 9) for page in range(1, 200)}
    assert slides_of(left, [0], {MAIN}, 3, 3, 199) == list(range(1, SLIDES_MAX + 1))


@dataclass(frozen=True)
class Printed:
    """A word of ten points by ten at (left, top)."""

    left: float
    top: float
    text: str = "word"

    @property
    def right(self):
        """Its right edge."""
        return self.left + 10

    @property
    def bottom(self):
        """Its bottom edge."""
        return self.top + 10


def blocks(words, lo, hi):
    """slide_blocks of words given as (left, top, line), each from that line of input 1, or of no known origin (None)."""
    came = [None if line is None else WordLines(((1, line),), "written") for _, _, line in words]
    return sorted(slide_blocks([Printed(x, y) for x, y, _ in words], came, {1}, lo, hi))


def test_the_rows_of_a_range_are_one_box():
    """Rows and words with nothing of another line between them join, however far apart a slide sets them; the bullet
    beside them, whose origin is not known, is no word of theirs."""
    words = [(0, 50, None), (20, 50, 7), (60, 50, 7), (20, 90, 8), (20, 130, 9)]
    assert blocks(words, 7, 8) == [(20, 50, 50, 50)]
    assert blocks(words, 1, 6) == []


def test_a_word_of_another_line_parts_the_box():
    """A mark never covers a word that is not the range's when the range prints on both sides of it."""
    assert blocks([(20, 50, 7), (20, 70, 9), (20, 90, 7)], 7, 7) == [(20, 50, 10, 10), (20, 90, 10, 10)]


def test_many_parts_are_one_box_around_all():
    """One slide is one place: a range strewn over it is shown as the area it is strewn over."""
    words = [(20 * k, 50, 7 if k % 2 else 9) for k in range(2 * BLOCKS_MAX + 2)]
    assert blocks(words, 7, 7) == [(20, 50, 20 * 2 * BLOCKS_MAX + 10, 10)]


def test_a_word_that_may_be_of_another_line_is_not_the_ranges():
    """Neither is a heading's name in the table of contents, which prints it on another slide."""
    word = [Printed(20, 50)]
    assert slide_blocks(word, [WordLines(((1, 7), (1, 30)), "written")], {1}, 7, 7) == []
    assert slide_blocks(word, [WordLines(((2, 7),), "written")], {1}, 7, 7) == []
    assert slide_blocks(word, [WordLines(((1, 7),), "listed")], {1}, 7, 7) == []


def test_again_lines_go_by_the_label_of_the_frame():
    """The label stands on the line that begins the frame, alone or among its options; a frame without one is shown
    once."""
    lines = [
        r"\begin{frame}[fragile, label = {one}]{Title}",
        "text",
        r"\end{frame}",
        r"\begin{frame}{Other}",
        "text",
        r"\end{frame}",
        r"\againframe<3>{one}",
        r"\againframe<1-2>[plain]{ two }",
        r"\againframe{one}",
    ]
    assert again_lines(lines, 2) == {7, 9}
    assert again_lines(lines, 5) == frozenset()
    assert again_lines(["text"], 1) == frozenset()
