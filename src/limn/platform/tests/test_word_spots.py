r"""word_spots: the row of the record that each word of a page stands in, also where a drawing was moved after TeX set it
(docs/adr/0107-lines-by-reading-order.md).

XeTeX moves what a coloured box holds as it writes the PDF, and SyncTeX records it where it was before.

Run: uv run pytest -q src/limn/platform/tests/test_word_spots.py
"""

from dataclasses import dataclass

import pytest

from limn.platform.page_nodes import Kind, Node, PageRecord
from limn.platform.word_spots import spotted

LEFT, WIDE, ROW, SPACE = 100.0, 200.0, 12.0, 3.0  # where a row starts and how wide, high and loose it is
WIDTHS = ((41.0, 17.0, 60.0, 30.0), (23.0, 52.0, 35.0, 44.0), (64.0, 28.0, 19.0, 47.0), (35.0, 33.0, 61.0, 22.0))


@dataclass(frozen=True)
class Printed:
    """A word of the page: its box and its text."""

    left: float
    top: float
    right: float
    bottom: float
    text: str = "heat"


class Page:
    """A page's record while it is made, of nodes that TeX made as it read a line of the text."""

    def __init__(self) -> None:
        """A page with the box TeX put it out in and the column in that."""
        self.nodes: list[Node] = []
        self.sheet = self.box(None, 0.0, 700.0, 600.0, 700.0, 0.0, "[")
        self.sheet.late = True
        self.column = self.box(self.sheet, LEFT, 650.0, WIDE, 600.0, 0.0, "[")

    def node(self, parent: Node | None, kind: Kind, h: float, v: float, w: float, up: float, down: float) -> Node:
        """A node in parent."""
        node = Node(kind, 1, 5, h, v, w, up, down, len(self.nodes), parent)
        self.nodes.append(node)
        if parent is not None:
            parent.kids.append(node)
        return node

    def box(self, parent: Node | None, h: float, v: float, w: float, up: float, down: float, kind: Kind = "(") -> Node:
        """A box in parent at (h, v), w wide, up above its baseline and down below."""
        return self.node(parent, kind, h, v, w, up, down)

    def row(self, parent: Node, v: float, widths: tuple[float, ...], w: float = WIDE) -> tuple[Node, list[Printed]]:
        """A row of words as wide as widths, with the baseline v, in a box w wide; and the words where TeX set them."""
        row, across, words = self.box(parent, LEFT, v, w, 8.0, 2.0), LEFT, list[Printed]()
        for width in widths:
            words.append(Printed(across, v - 8.0, across + width, v + 2.0))
            across += width + SPACE
            self.node(row, "g", across - SPACE, v, 0.0, 0.0, 0.0)
            self.node(row, "k", across, v, SPACE, 0.0, 0.0)
        return row, words

    def drawing(self) -> tuple[Node, Node]:
        """A box of the size of four rows, and the one of no size in it that holds what is drawn."""
        outer = self.box(self.column, LEFT, 300.0, WIDE, 5 * ROW, 0.0)
        return outer, self.box(outer, LEFT, 300.0, 0.0, 0.0, 0.0)

    @property
    def record(self) -> PageRecord:
        """The page's record."""
        return PageRecord(tuple(self.nodes), {1: "/copy/main.tex"})


def moved(words: list[Printed], down: float) -> list[Printed]:
    """The words as far down the page."""
    return [Printed(word.left, word.top + down, word.right, word.bottom + down, word.text) for word in words]


@pytest.mark.parametrize("down", [0.0, ROW], ids=["where TeX set it", "a row lower"])
def test_the_words_of_a_drawing_stand_in_its_rows_only_where_it_was_not_moved(down):
    """A word of a drawing that XeTeX moved by a row lies over the row beside its own. It is told the box of the drawing,
    whose reading order tells the rest, and not that row."""
    page = Page()
    outer, held = page.drawing()
    rows = [page.row(held, 260.0 + ROW * number, widths) for number, widths in enumerate(WIDTHS)]
    words = [word for _, printed in rows[:-1] for word in moved(printed, down)]
    spots = spotted(words, page.record)
    if down:
        assert [spot and (spot.row.at, spot.before, spot.fits) for spot in spots] == [(outer.at, -1, False)] * len(
            words
        )
    else:
        assert [spot and spot.row.at for spot in spots] == [row.at for row, printed in rows[:-1] for _ in printed]


def test_a_label_that_fits_the_row_it_lies_over_by_chance_is_of_the_drawing_whose_others_lie_over_none():
    """TeX sets each label of a picture at one place, and XeTeX moves it from there to its own: of the words in the box of
    the picture's size, one may lie over a row that is another's, and the rest over nothing."""
    page = Page()
    outer, held = page.drawing()
    _, printed = page.row(held, 270.0, (30.0,))
    apart = [Printed(LEFT + 60.0 * at, 280.0, LEFT + 30.0 + 60.0 * at, 290.0) for at in range(3)]
    spots = spotted([*printed, *apart], page.record)
    assert [spot and (spot.row.at, spot.fits) for spot in spots] == [(outer.at, False)] * 4


def test_the_text_around_a_moved_drawing_is_told_its_own_rows():
    """Only what is in the drawing was moved; the row above it stands where the record has it."""
    page = Page()
    row, above = page.row(page.column, 200.0, WIDTHS[0])
    _, held = page.drawing()
    drawn = [page.row(held, 260.0 + ROW * number, widths)[1] for number, widths in enumerate(WIDTHS)]
    words = above + [word for printed in drawn[:-1] for word in moved(printed, ROW)]
    assert [spot and spot.row.at for spot in spotted(words, page.record)[: len(above)]] == [row.at] * len(above)


def test_a_word_of_a_moved_drawing_on_the_baseline_of_the_text_around_it_is_no_word_of_that_text():
    """The drawing stands in a line of text, and one of its rows was moved onto the line's own baseline. Its words are the
    drawing's, those beside it are the line's."""
    page = Page()
    line, text = page.row(page.column, 300.0, (40.0, 40.0), w=2 * WIDE)
    line.up = 5 * ROW
    left = LEFT + 100.0
    outer = page.box(line, left, 300.0, WIDE, 5 * ROW, 0.0)
    held = page.box(outer, left, 300.0, 0.0, 0.0, 0.0)
    for number, widths in enumerate(WIDTHS):
        page.row(held, 300.0 - ROW * (4 - number), widths)
    drawn = [Printed(left + 7.0 + 45.0 * at, 292.0, left + 40.0 + 45.0 * at, 302.0) for at in range(4)]
    above = [Printed(left + 7.0 + 45.0 * at, 280.0, left + 40.0 + 45.0 * at, 290.0) for at in range(4)]
    spots = spotted([*text, *above, *drawn], page.record)
    assert [spot and spot.row.at for spot in spots] == [line.at] * 2 + [outer.at] * 8


def test_a_word_over_the_row_that_holds_a_moved_drawing_is_somewhere_in_it():
    """The box of a drawing's size may be a row with a baseline of its own. What was moved onto that stands beside nothing
    there."""
    page = Page()
    outer, held = page.drawing()
    for number, widths in enumerate(WIDTHS):
        page.row(held, 300.0 - ROW * (4 - number), widths)
    page.node(outer, "g", LEFT + 5.0, 300.0, 0.0, 0.0, 0.0)
    words = [Printed(LEFT + 25.0, v - 8.0, LEFT + 70.0, v + 2.0) for v in (276.0, 288.0, 300.0)]
    spots = spotted(words, page.record)
    assert [spot and (spot.row.at, spot.before, spot.after) for spot in spots] == [(outer.at, -1, 2)] * 3


def test_a_word_over_a_frame_that_is_far_wider_stands_not_in_it():
    r"""mdframed sets its frame in a row of no width. Where the row ends is told by the frame, so that words which were
    moved over it do not seem to fill it."""
    page = Page()
    outer, held = page.drawing()
    frame = page.box(held, LEFT, 260.0, 0.0, 8.0, 2.0)
    page.node(frame, "k", LEFT, 260.0, 0.0, 0.0, 0.0)
    page.box(frame, LEFT, 260.0, WIDE, 8.0, 2.0, "h")
    (spot,) = spotted([Printed(LEFT, 252.0, LEFT + 60.0, 262.0)], page.record)
    assert spot is not None
    assert (spot.row.at, spot.fits) == (outer.at, False)


def test_text_in_a_box_of_its_own_size_is_no_drawing():
    r"""What an \mbox holds stands where the record has it, whether a word there fits the row or not."""
    page = Page()
    around = [page.row(page.column, 100.0 + ROW * number, widths)[1] for number, widths in enumerate(WIDTHS)]
    line = page.box(page.column, LEFT, 200.0, WIDE, 8.0, 2.0)
    row, _ = page.row(line, 200.0, (40.0, 40.0), w=83.0)
    *_, spot = spotted([*sum(around, []), Printed(LEFT + 20.0, 192.0, LEFT + 60.0, 202.0)], page.record)
    assert spot is not None
    assert (spot.row.at, spot.fits) == (row.at, False)


def test_a_word_moved_out_of_every_box_keeps_the_row_it_lies_over():
    """A word that hangs out of the box of its drawing is in no box once the drawing is known to have been moved: the row
    under it is the best that is known."""
    page = Page()
    outer = page.box(page.sheet, LEFT, 676.0, WIDE, 22.0, 0.0)
    held = page.box(outer, LEFT, 676.0, 0.0, 0.0, 0.0)
    rows = [page.row(held, 664.0 + ROW * number, widths) for number, widths in enumerate(WIDTHS)]
    words = moved(rows[0][1], ROW) + moved(rows[1][1], ROW)
    spots = spotted(words, page.record)
    assert [spot and spot.row.at for spot in spots] == [outer.at] * 4 + [rows[2][0].at] * 4


def test_a_word_in_1500_changed_boxes_one_in_the_other_is_told_its_row():
    r"""\scalebox commands, each in the next, that make their text twice as large and half as large in turn: the search
    for the row goes into each of them without a call in a call."""
    page = Page()
    parent, wide, high = page.column, 60.0, 10.0
    for number in range(1500):
        inner = 0.5 if number % 2 == 0 else 2.0
        outer = page.box(parent, LEFT, 300.0, wide, high, 0.0)
        wide, high = wide * inner, high * inner
        lap = page.box(outer, LEFT, 300.0, 0.0, high, 0.0)
        parent = page.box(lap, LEFT, 300.0, wide, high, 0.0)
    row, words = page.row(parent, 300.0, (20.0, 30.0), w=wide)
    assert [spot and spot.row.at for spot in spotted(words, page.record)] == [row.at] * 2


def test_a_word_begins_behind_the_start_of_its_row_or_the_space_before_it_and_else_behind_nothing():
    """What a picture prints begins where no node is, and so does a word whose box a font draws wider than it was set."""
    page = Page()
    row, words = page.row(page.column, 200.0, WIDTHS[0])
    off = Printed(words[2].left + 4.0, words[2].top, words[2].right, words[2].bottom)
    spots = spotted([*words[:2], off, words[3]], page.record)
    assert [spot and spot.behind for spot in spots] == [(row.at, -1), (row.at, 1), None, (row.at, 5)]
