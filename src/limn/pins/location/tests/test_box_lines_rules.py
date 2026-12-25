"""box_lines_rules: which lines a dragged box is answered with, from where each word of the page came from
(docs/adr/0107-lines-by-reading-order.md D8, theorem 3).

Every page here is a few words down one or two columns, each told as printed_lines tells it.

Run: uv run pytest -q src/limn/pins/location/tests/test_box_lines_rules.py
"""

from collections.abc import Sequence
from dataclasses import dataclass

import pytest
from hypothesis import given, strategies as st

from limn.pins.location.box_lines_rules import (
    AmongLines,
    CalledOn,
    NotTold,
    OfAnotherFile,
    OfNoLine,
    OnLines,
    Side,
    TracedWord,
    box_lines,
    is_number,
    sides,
)
from limn.platform.page_nodes import How, WordLines
from limn.platform.tex_order import ReadingOrder, reading_order

LINES = ["one", "two", "", "three", "% a comment", "four", "five", "six", "\\label{here}", "eight"]


def order_of(*files: Sequence[str]) -> ReadingOrder:
    """The reading order of a manuscript whose inputs are main.tex, a.tex and so on."""
    names = {number: f"/copy/{name}.tex" for number, name in enumerate(("main", "a", "b")[: len(files)], 1)}
    texts = {names[number]: lines for number, lines in enumerate(files, 1)}
    return reading_order(names, texts.get)


ORDER = order_of(LINES)


def word(
    *lines: int,
    text: str = "word",
    how: How = "written",
    side: Side = "held",
    seat: float = 0.0,
    tag: int = 1,
    of: int = 0,
    by: Sequence[int] = (),
) -> TracedWord:
    """A word that may have come from lines of input tag; seat: its place on the page, of: the text it is one word of."""
    came = WordLines(
        tuple((tag, line) for line in lines), how, text=of, seat=(0, seat), by=tuple((tag, line) for line in by)
    )
    number = text.isdigit()
    return TracedWord(float(len(text)), number, came, side)


def test_a_box_is_on_every_line_its_words_surely_came_from():
    """The shortest range that holds them, with the part of the letters that each word has."""
    got = box_lines([word(1), word(2), word(2)], ORDER)
    assert isinstance(got, OnLines)
    assert (got.input, got.lo, got.hi, got.also) == (1, 1, 2, None)
    assert [(share.lines, round(share.part, 2)) for share in got.shares] == [((1,), 0.33), ((2,), 0.33), ((2,), 0.33)]


def test_a_word_that_may_be_of_several_lines_widens_the_range_no_further_than_the_line_beside_it():
    """It lies on the range where one of its lines does; a line past a comment or a blank line is the next one."""
    for lines, wide in (((4, 9), (4, 4)), ((6, 9), (4, 6)), ((2, 9), (2, 4)), ((8, 9), (4, 4))):
        got = box_lines([word(4), word(*lines)], ORDER)
        assert isinstance(got, OnLines) and (got.lo, got.hi) == wide


def test_a_number_that_a_far_line_prints_does_not_pull_the_range_there():
    """A note's mark or a row's number stands beside text of other lines than its command."""
    got = box_lines([word(1), word(9, text="12", how="between")], ORDER)
    assert isinstance(got, OnLines) and (got.lo, got.hi) == (1, 1)


def test_a_word_or_a_year_that_one_line_tells_is_on_the_range_however_far():
    """A sign of a formula with one line of its own, and digits the manuscript writes, are as sure as a word."""
    for each in (word(10, text="x", how="between"), word(10, text="1998")):
        got = box_lines([word(1), each], ORDER)
        assert isinstance(got, OnLines) and (got.lo, got.hi) == (1, 10)


def test_a_word_of_several_lines_widens_the_place_nearest_to_it():
    """Of two places it may adjoin one alone."""
    outside = [word(line, seat=line, side="beyond", text="outside") for line in (4, 6)]
    held = [word(1, seat=1), word(1, seat=1), word(8, seat=8), word(2, 7, seat=9)]
    got = box_lines([*held, *outside], ORDER)
    assert isinstance(got, OnLines) and (got.lo, got.hi, got.also) == (1, 2, 8)
    got = box_lines([*held[:3], word(7, 10, seat=9), *outside], ORDER)
    assert isinstance(got, OnLines) and (got.lo, got.hi, got.also) == (1, 1, 7)


def test_a_line_of_code_parts_a_number_from_the_range():
    """Past anything but a blank line or a comment a line is not the next one, for a number and for a word of two lines."""
    for each in (word(10, text="7", how="between"), word(1, 10)):
        got = box_lines([word(8), each], ORDER)
        assert isinstance(got, OnLines) and (got.lo, got.hi) == (8, 8)


def test_a_box_of_two_files_is_on_the_one_more_of_its_letters_are_of():
    """One pin names one file."""
    order = order_of(["heat", "\\input{a}"], ["loss of the wall"])
    got = box_lines([word(1, of=1), word(1, tag=2, of=2), word(1, tag=2, of=2)], order)
    assert isinstance(got, OnLines) and (got.input, got.lo) == (2, 1)
    got = box_lines([word(1, of=1), word(1, of=1), word(1, tag=2, of=2)], order)
    assert isinstance(got, OnLines) and (got.input, got.lo) == (1, 1)


def test_a_box_over_two_places_is_on_the_one_more_of_its_words_are_on():
    """The other place is named, and what is printed between them outside the box is what parts them."""
    left, right = [word(1, seat=1), word(2, seat=2)], [word(9, seat=8)]
    between = [word(line, seat=line, side="beyond", text="outside") for line in (4, 6, 7)]
    got = box_lines([*left, *between, *right], ORDER)
    assert isinstance(got, OnLines) and (got.lo, got.hi, got.also) == (1, 2, 9)
    beside = [word(line, seat=line, side="level", text="outside") for line in (4, 6, 7)]
    got = box_lines([*left, *beside, *right], ORDER)  # what stands level with the box is of its rows
    assert isinstance(got, OnLines) and (got.lo, got.hi, got.also) == (1, 9, None)
    other = [word(10, seat=line, side="beyond", text="outside") for line in (4, 6, 7)]
    got = box_lines([*left, *other, *right], ORDER)  # it comes from no line between the two
    assert isinstance(got, OnLines) and (got.lo, got.hi, got.also) == (1, 9, None)
    got = box_lines([*left, *right], ORDER)  # nothing else is printed between them
    assert isinstance(got, OnLines) and (got.lo, got.hi, got.also) == (1, 9, None)


def test_a_float_that_the_source_holds_between_two_lines_of_a_box_does_not_part_them():
    """Its text is printed elsewhere, before or after both."""
    floated = [word(4, seat=0.5, side="beyond", text="a long caption"), word(6, seat=9, side="beyond", text="another")]
    got = box_lines([word(2, seat=1), *floated, word(7, seat=2)], ORDER)
    assert isinstance(got, OnLines) and (got.lo, got.hi, got.also) == (2, 7, None)


def test_a_box_of_signs_alone_is_among_all_their_lines():
    """No text tells one line from the others, so all are answered."""
    got = box_lines([word(4, 6, text="x", how="between"), word(6, 7, text="y", how="between")], ORDER)
    assert isinstance(got, AmongLines) and (got.lo, got.hi) == (4, 7)


def test_the_text_of_macros_alone_is_told_by_their_calls():
    """With a word of the manuscript beside it, the box is on that word's line."""
    assert isinstance(box_lines([word(4, how="called")], ORDER), CalledOn)
    assert isinstance(box_lines([word(4, 6, how="called")], ORDER), CalledOn)
    assert isinstance(box_lines([word(4, how="called"), word(4)], ORDER), OnLines)


def test_the_text_of_a_file_that_is_not_the_manuscripts_own_is_told_by_that_file():
    """Its paragraphs that the box holds words of, but for one it holds the number of alone."""
    entries = [word(3, how="read", tag=2), word(3, how="read", tag=2), word(8, how="read", tag=2, text="14")]
    assert box_lines(entries, ORDER) == OfAnotherFile(2, (3,))
    assert box_lines(entries[2:], ORDER) == OfAnotherFile(2, (8,))
    got = box_lines([*entries[:1], word(1)], ORDER)  # no more than half of the box
    assert isinstance(got, OnLines) and (got.lo, got.hi) == (1, 1)


def test_a_page_number_is_of_no_line_and_a_picture_does_not_tell():
    """What TeX prints as the page leaves is of no line; words no record holds, a picture's, leave the box untold."""
    page = TracedWord(1.0, True, WordLines((), "page"), "held")
    assert box_lines([page], ORDER) == OfNoLine()
    picture = TracedWord(6.0, False, None, "held")
    assert box_lines([picture, picture, word(4)], ORDER) == NotTold()
    assert box_lines([page, TracedWord(1.0, True, None, "held")], ORDER) == NotTold()
    assert box_lines([], ORDER) == NotTold()
    assert isinstance(box_lines([picture, word(4), word(4)], ORDER), OnLines)


def test_an_entry_of_a_table_of_contents_is_told_by_its_heading_and_several_by_the_command():
    """One entry is on the heading it names, several are on the line that prints the table."""
    first, second = word(4, how="listed", of=1, by=[2]), word(8, how="listed", of=2, by=[2])
    got = box_lines([first, first], ORDER)
    assert isinstance(got, OnLines) and (got.lo, got.hi) == (4, 4)
    got = box_lines([first, second], ORDER)
    assert isinstance(got, OnLines) and (got.lo, got.hi) == (2, 2)


def test_a_file_read_in_the_middle_of_a_sentence_is_told_by_the_line_that_reads_it():
    """A number kept in a file of its own is of the sentence's line where the box holds the sentence too."""
    order = order_of(["The wall loses", "\\input{a} of its heat", "today."], ["twelve percent"])
    outer, inner = [word(1, of=5), word(3, of=5)], word(1, tag=2, of=5)
    got = box_lines([outer[0], inner, inner, inner, outer[1]], order)
    assert isinstance(got, OnLines) and (got.input, got.lo, got.hi) == (1, 1, 3)
    got = box_lines([inner], order)
    assert isinstance(got, OnLines) and (got.input, got.lo, got.hi) == (2, 1, 1)


@given(st.lists(st.sets(st.integers(1, 10), min_size=1, max_size=3), min_size=1, max_size=8))
def test_a_range_holds_every_line_that_one_place_of_the_text_surely_has(held):
    """Theorem 3: where nothing outside the box parts it, each word that came from one line has it in the range."""
    got = box_lines([word(*sorted(lines), how="written" if len(lines) == 1 else "between") for lines in held], ORDER)
    if any(len(lines) == 1 for lines in held):
        assert isinstance(got, OnLines) and got.also is None
        assert all(got.lo <= min(lines) <= got.hi for lines in held if len(lines) == 1)
    else:
        assert isinstance(got, AmongLines)
        assert all(got.lo <= line <= got.hi for lines in held for line in lines)


@dataclass(frozen=True)
class Printed:
    """A word on a page."""

    left: float
    top: float
    right: float
    bottom: float
    text: str = "word"


def test_a_box_holds_the_rows_whose_middle_it_covers():
    """The row it cuts the edge of is beyond it, the words beside it are level with it."""
    rows = [Printed(10, 10, 30, 20), Printed(40, 10, 60, 20), Printed(10, 22, 30, 32)]
    assert list(sides(rows, 8, 8, 32, 24)) == ["held", "level", "beyond"]
    assert list(sides(rows, 35, 8, 65, 24)) == ["level", "held", "beyond"]


def test_a_point_or_a_stroke_holds_the_words_it_touches():
    """A box without any height holds no middle."""
    rows = [Printed(10, 10, 30, 20), Printed(40, 10, 60, 20), Printed(10, 30, 30, 40), Printed(70, -10, 80, 0)]
    assert list(sides(rows, 20, 12, 20, 12)) == ["held", "level", "beyond", "beyond"]
    assert list(sides(rows, 5, 11, 65, 11)) == ["held", "held", "beyond", "beyond"]


@pytest.mark.parametrize(
    ("text", "number"), [("12", True), ("(3)", True), ("iv.", True), ("–", True), ("heat", False), ("2a", False)]
)
def test_a_number_is_what_pages_are_counted_by(text, number):
    """Digits, Roman numbers and signs alone, in brackets or not."""
    assert is_number(Printed(0, 0, 1, 1, text)) is number
