"""right_to_left: the words of a page whose text is read from right to left, whole and in the order they are read; and
leftward_rows: the record of such a page in the order TeX made it (docs/adr/0107-lines-by-reading-order.md).

Run: uv run pytest -q src/limn/platform/tests/test_right_to_left.py
"""

import time
from dataclasses import dataclass

import pytest

from limn.platform.leftward_rows import read_leftwards
from limn.platform.page_nodes import Kind, Node, PageRecord
from limn.platform.right_to_left import (
    as_read,
    in_reading_order,
    pieces_joined,
    plain,
    printed_rows,
    turned_stretches,
)

from helpers_cpu import cpu_budget


@dataclass(frozen=True)
class Printed:
    """A word of the page: its box and its text."""

    left: float
    top: float
    right: float
    bottom: float
    text: str


def row(*words: str, top: float = 100.0, space: float = 3.0) -> list[Printed]:
    """Words side by side from the left edge, each letter 5 points wide."""
    out: list[Printed] = []
    at = 50.0
    for word in words:
        out.append(Printed(at, top, at + 5.0 * len(word), top + 10.0, word))
        at = out[-1].right + space
    return out


@pytest.mark.parametrize(
    ("printed", "read"),
    [
        ("heat", "heat"),
        ("12.5", "12.5"),
        ("ןולח", "חלון"),
        (".ןולח", "חלון."),
        ("(ןולח)", "(חלון)"),
        ("12.5-ל", "ל-12.5"),
        ("LaTeX-ב", "ב-LaTeX"),
        ("\ufe8d\u0644\ufe8f", "ب" + "ل" + "ا"),  # the forms letters are drawn in
        ("\ufefb", "لا"),  # one sign for two letters
    ],
)
def test_a_word_is_read_from_the_right_and_a_number_in_it_is_not(printed: str, read: str) -> None:
    """The letters of a word come out as a keyboard gives them, in the order they are read."""
    assert as_read(printed) == read


def test_marks_of_the_direction_are_no_part_of_a_text() -> None:
    """pdftotext marks where the direction turns; a text without a letter read from the right is left alone."""
    assert plain("\u202b\ufe8d\u0644\u202c\n") == "ال\n"
    assert plain("\u202aﬁne\u202c") == "\u202aﬁne\u202c"


def test_letters_printed_one_by_one_are_one_word() -> None:
    """LuaTeX sets each letter by itself: those that touch are one word, and a Latin word is as pdftotext has it."""
    words = [*row("ן", "ו", "ל", "ח", space=0.0), Printed(75.0, 100.0, 90.0, 110.0, "and")]
    assert pieces_joined(words) == [(0, 1, 2, 3), (4,)]


def test_a_latin_name_stands_from_left_to_right_in_a_row_read_from_the_right() -> None:
    """The words of a name keep their order, and two numbers beside each other are read as the row is."""
    line = row("קיר", "7", "5", "אנרגיה", "LaTeX", "package", "חלון")
    assert [line[at].text for at in in_reading_order(line)] == ["חלון", "LaTeX", "package", "אנרגיה", "5", "7", "קיר"]
    rows = printed_rows(line)
    assert [each.leftward for each in rows] == [True]
    assert turned_stretches(line, rows)[4] == (line[4].left, line[5].right)


def test_a_hebrew_name_in_an_english_row_is_turned_alone() -> None:
    """The row is read from the left, and the two words of the name from the right."""
    line = row("the", "word", "קיר", "חלון", "means", "a", "wall")
    assert [line[at].text for at in in_reading_order(line)] == ["the", "word", "חלון", "קיר", "means", "a", "wall"]


def test_two_columns_are_read_one_by_one() -> None:
    """A wide space parts two rows."""
    left, right = row("קיר", "חלון"), row("עיר", "אוויר")
    words = [*left, *(Printed(w.left + 200, w.top, w.right + 200, w.bottom, w.text) for w in right)]
    assert [len(each.words) for each in printed_rows(words)] == [2, 2]


ENGLISH = ("We", "walked", "along", "the", "river", "all", "day")
HEBREW = ("קיר", "חלון", "אנרגיה", "שיטה", "מדידה", "תוצאות")


@pytest.mark.parametrize(
    ("beside", "words", "leftward"),
    [
        (ENGLISH, ("Next", "םילשורי"), False),  # more of its letters are Hebrew
        (ENGLISH, ("the", "phrase", "תא", "םיהלא", "ארב", "תישארב"), False),
        (HEBREW, ("in", "the", "beginning", "of", "days", "קיר"), True),  # most of its letters are Latin
        (HEBREW, ("Next", "םילשורי"), True),
        (ENGLISH, HEBREW[:4], True),
        (ENGLISH, (*HEBREW, "LaTeX"), True),  # a sentence of its own, and no word in an English one
    ],
)
@pytest.mark.parametrize("above", [True, False])
def test_a_row_of_both_directions_is_read_as_the_rows_next_to_it(beside, words, leftward, above) -> None:
    """A foreign name in the last row of a paragraph is most of it, and turns it no more than it does another row."""
    tops = (100.0, 112.0) if above else (112.0, 100.0)
    lines = [*row(*beside, top=tops[0]), *row(*words, top=tops[1])]
    (found,) = [each for each in printed_rows(lines) if lines[each.words[0]].top == tops[1]]
    assert found.leftward is leftward


def test_a_row_of_both_directions_far_from_others_is_read_as_most_of_its_letters() -> None:
    """The row of another column, and one a wide space away, say nothing of it."""
    alone = row("Next", "םילשורי", top=100.0)
    far = [Printed(w.left + 300, w.top, w.right + 300, w.bottom, w.text) for w in row(*ENGLISH, top=112.0)]
    assert [each.leftward for each in printed_rows([*alone, *far])] == [True, False]
    assert [each.leftward for each in printed_rows([*alone, *row(*ENGLISH, top=160.0)])] == [True, False]


def test_a_row_of_thousands_of_letters_is_joined_quickly() -> None:
    """LuaTeX makes a word of every letter: each looks at the one before it alone."""
    words = row(*("א" for _ in range(30_000)), space=0.0)
    start = time.process_time()
    assert len(pieces_joined(words)) == 1
    assert time.process_time() - start < cpu_budget(0.5)


class Page:
    """A page's record while it is made, with one row of the text."""

    def __init__(self, row_at: float) -> None:
        """A page with the box TeX put it out in, and a row that is recorded at row_at and 100 points wide."""
        self.nodes: list[Node] = []
        sheet = self.node(None, "[", 0.0, 9, w=600.0)
        self.row = self.node(sheet, "(", row_at, 9, w=100.0)

    def node(self, parent: Node | None, kind: Kind, h: float, line: int, w: float = 0.0) -> Node:
        """A node in parent at h."""
        node = Node(kind, 1, line, h, 108.0, w, 8.0, 2.0, len(self.nodes), parent)
        self.nodes.append(node)
        if parent is not None:
            parent.kids.append(node)
        return node

    def read(self, *texts: str) -> Node:
        """The row of the record as it is read, with three words over it, Hebrew ones where no others are named."""
        words = [
            Printed(at, 100.0, at + 28.0, 110.0, text)
            for at, text in zip((100.0, 136.0, 172.0), texts or ["חלון"] * 3, strict=False)
        ]
        record, _ = read_leftwards(PageRecord(tuple(self.nodes), {}), words, printed_rows(words))
        assert [node.at for node in record.nodes] == list(range(len(record.nodes)))
        return record.nodes[1]


def test_a_row_xetex_turned_round_is_put_in_the_order_it_was_made() -> None:
    """The record holds the last word first, but what begins the direction and what the row ends with stay at its ends."""
    page = Page(100.0)
    for kind, h, line in (("$", 100.0, 3), ("g", 132.0, 5), ("g", 168.0, 4), ("g", 200.0, 6)):
        page.node(page.row, kind, h, line)
    row = page.read()
    assert row.leftward
    assert [(kid.kind, kid.line, kid.h) for kid in row.kids] == [
        ("$", 3, 200.0),
        ("g", 4, 168.0),
        ("g", 5, 132.0),
        ("g", 6, 100.0),
    ]


def test_spaces_of_words_xetex_wrote_as_one_tell_the_last_line_alone() -> None:
    """All of them are recorded where the words begin, so that none says which word it stands behind."""
    page = Page(100.0)
    for kind, h, line, w in (("$", 100.0, 3, 0.0), ("k", 100.0, 5, 3.0), ("k", 100.0, 4, 3.0), ("k", 200.0, 5, 0.0)):
        page.node(page.row, kind, h, line, w)
    assert [(kid.kind, kid.line) for kid in page.read().kids] == [("$", 3), ("k", 5), ("k", 5)]


def test_a_row_of_luatex_is_in_order_and_stands_left_of_its_recorded_edge() -> None:
    """LuaTeX records a row from the right, where it begins."""
    page = Page(200.0)
    for h, line in ((168.0, 4), (132.0, 5), (100.0, 6)):
        page.node(page.row, "g", h, line)
    row = page.read()
    assert (row.leftward, row.h) == (True, 100.0)
    assert [kid.line for kid in row.kids] == [4, 5, 6]


def test_a_page_read_from_the_left_keeps_its_record() -> None:
    """Nothing is copied where no row is read from the right."""
    page = Page(100.0)
    record = PageRecord(tuple(page.nodes), {})
    words = row("heat", "flow")
    assert read_leftwards(record, words, printed_rows(words))[0] is record


def test_a_line_with_a_hebrew_name_is_read_from_the_left_where_its_record_begins_there() -> None:
    """Most letters are Hebrew, but LuaTeX would record a line read from the right at its right edge, and XeTeX with a
    mark of the direction before its first word."""
    page = Page(100.0)
    for h, line in ((132.0, 4), (168.0, 5), (200.0, 6)):
        page.node(page.row, "g", h, line)
    row = page.read("At", "חלון", "חלון")
    assert not row.leftward
    assert [kid.line for kid in row.kids] == [4, 5, 6]


@pytest.mark.parametrize(("at", "leftward"), [((100.0, 136.0), False), ((236.0, 272.0), True)])
def test_a_short_line_with_a_mark_of_the_direction_begins_at_the_edge_it_stands_at(at, leftward) -> None:
    """Some documents have XeTeX mark each line, whichever way it is read."""
    page = Page(100.0)
    page.row.w = 200.0
    page.node(page.row, "$", 100.0, 3)
    page.node(page.row, "g", at[1] - 4.0, 4)
    words = [Printed(here, 100.0, here + 28.0, 110.0, text) for here, text in zip(at, ("LaTeX", "חלון"), strict=True)]
    record, rows = read_leftwards(PageRecord(tuple(page.nodes), {}), words, printed_rows(words))
    assert record.nodes[1].leftward is leftward
    assert [each.leftward for each in rows] == [leftward]


def test_a_long_page_read_from_the_right_is_put_in_order_quickly() -> None:
    """A line looks at the words at its height, and a word that stands beside all of them is one of these."""
    page, words = Page(100.0), [Printed(400.0, 0.0, 410.0, 80_000.0, "stamp")]
    for number in range(6_000):
        line = Node("(", 1, 9, 100.0, 12.0 * number + 8.0, 100.0, 8.0, 2.0, len(page.nodes), page.nodes[0])
        page.nodes.append(line)
        page.nodes[0].kids.append(line)
        page.node(line, "g", 132.0, 4)
        words.append(Printed(100.0, 12.0 * number, 130.0, 12.0 * number + 10.0, "חלון"))
    rows = printed_rows(words)
    start = time.process_time()
    record, _ = read_leftwards(PageRecord(tuple(page.nodes), {}), words, rows)
    assert time.process_time() - start < cpu_budget(0.5)
    assert sum(node.leftward for node in record.nodes) == 6_000
