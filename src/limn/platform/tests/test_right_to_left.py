"""right_to_left: the words of a page whose text is read from right to left, whole and in the order they are read; and
leftward_rows: the record of such a page in the order TeX made it (docs/adr/0107-lines-by-reading-order.md).

Run: uv run pytest -q src/limn/platform/tests/test_right_to_left.py
"""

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

    def read(self) -> Node:
        """The row of the record as it is read, with three Hebrew words over it."""
        words = [Printed(at, 100.0, at + 28.0, 110.0, "חלון") for at in (100.0, 136.0, 172.0)]
        record = read_leftwards(PageRecord(tuple(self.nodes), {}), words, printed_rows(words))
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
    assert read_leftwards(record, words, printed_rows(words)) is record
