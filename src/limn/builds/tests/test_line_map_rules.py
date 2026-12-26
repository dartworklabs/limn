"""Which lines a drag is on, from a map that says how each line was found."""

import json
from pathlib import Path
from typing import NamedTuple

import pytest
from hypothesis import given, strategies as st

from limn.builds import typst_parse
from limn.builds.line_map_rules import NEAR
from limn.builds.queries import LineMapGeometry
from limn.builds.typst_parse import Mark

ALL = (0.0, 0.0, 1.0, 1.0)  # a box over the whole page
FILES = {"main.typ": ["x"] * 90, "t.typ": ["x"] * 90}


def mark(line, letters=20, how="written", other=None, file="main.typ", row=0):
    """A mark over a whole row of page 1."""
    return Mark(file, line, 1, (0.1, 0.05 + 0.03 * row, 0.8, 0.02), how, letters, other)


def lines_at_box(marks, page, box):
    """The answer to a drag over a map of these marks: file, lo, hi, share, also."""
    geometry = LineMapGeometry(Path("/src"), Path("/none"))
    geometry.__dict__["marks"] = marks
    got = geometry.answer(page, box)
    return got and Said(got.file.name, got.lo, got.hi, got.share, got.also)


class Said(NamedTuple):
    """An answer with the file by its name."""

    file: str
    lo: int
    hi: int
    share: float
    also: int | None


def answer(*marks):
    """What a drag over the page holds: file, lines, share and the line left out."""
    got = lines_at_box([m._replace(rect=(0.1, 0.05 + 0.03 * i, 0.8, 0.02)) for i, m in enumerate(marks)], 1, ALL)
    return got and (got.file, got.lo, got.hi, round(got.share, 2), got.also)


def test_a_name_that_a_paragraph_prints_is_the_paragraphs():
    """`The #plant pump`: the name is written elsewhere, in another file even, and the drag is on the paragraph alone."""
    plant = mark(3, 9, "called", ("t.typ", 40))
    assert answer(mark(3, 3), plant, mark(3, 8)) == ("main.typ", 3, 3, 1.0, None)
    handed = mark(40, 9, "handed", ("main.typ", 3), "t.typ")
    assert answer(mark(3, 8), handed, mark(4, 8)) == ("main.typ", 3, 4, 1.0, None)


def test_a_line_that_only_passes_strings_on_does_not_widen_the_answer():
    """Two rows of an array that a loop eight lines below prints: the rows are the answer, not the lines up to the loop."""
    loop = ("main.typ", 13)
    rows = [mark(6, 10, "handed", loop), mark(13, 1, "called"), mark(7, 10, "handed", loop), mark(13, 0)]
    assert answer(*rows) == ("main.typ", 6, 7, 1.0, None)


def test_a_mark_that_holds_next_to_no_letter_is_answered_when_no_other_line_is_held():
    """A sign on a line that passes on its own string, and two that pass each other's: the box is on them all the same."""
    assert answer(mark(3, 0, "handed", ("main.typ", 3))) == ("main.typ", 3, 3, 1.0, None)
    crossed = mark(3, 0, "handed", ("main.typ", 4)), mark(4, 0, "handed", ("main.typ", 3))
    assert answer(*crossed) == ("main.typ", 3, 4, 1.0, None)


def test_text_of_another_file_is_left_out_and_told():
    """A drag over a line of the template and one of the manuscript is on the longer one, and says how much of it."""
    assert answer(mark(9, 30), mark(5, 10, file="t.typ")) == ("main.typ", 9, 9, 0.75, None)


def test_a_far_line_of_the_same_file_is_left_out_and_named():
    """Two columns side by side: lines 5 and 70, with much text between them that the box does not hold."""
    between = [Mark("main.typ", n, 2, (0.1, 0.1, 0.8, 0.02), "written", 60) for n in range(20, 40)]
    got = lines_at_box([mark(5, 30), mark(70, 20, row=1), *between], 1, ALL)
    assert got == ("main.typ", 5, 5, 0.6, 70)


def test_a_box_over_many_places_is_no_line():
    """A page of one line each from many far places has no answer that would hold a quarter of it."""
    between = [Mark("main.typ", n, 2, (0.1, 0.1, 0.8, 0.02), "written", 900) for n in range(1, 90)]
    drag = [mark(n, 20, row=i) for i, n in enumerate((1, 15, 30, 45, 60, 75))]
    assert lines_at_box([*drag, *between], 1, ALL) is None


def test_a_word_known_only_by_the_text_beside_it_is_no_sure_answer():
    """Two authors in one row, one with no line of its own: a drag on that one alone names the line, but not as sure. The
    number of a list item is no such word."""
    assert answer(mark(12, 9, "beside")) == ("main.typ", 12, 12, 0.0, None)
    assert answer(mark(12, 1, "beside")) == ("main.typ", 12, 12, 1.0, None)


def test_the_number_before_a_heading_is_not_missed():
    """A template prints "2.1" from its own file before the manuscript's heading: the heading is the whole answer. A word
    from there is told."""
    assert answer(mark(8, 2, "called", file="t.typ"), mark(30, 9)) == ("main.typ", 30, 30, 1.0, None)
    assert answer(mark(8, 7, "called", file="t.typ"), mark(30, 21)) == ("main.typ", 30, 30, 0.75, None)


def test_a_box_that_takes_the_edge_of_a_neighbour_is_not_on_it():
    """A drag over a word that ends a hair into the next one holds the first alone."""
    marks = [
        Mark("main.typ", 3, 1, (0.1, 0.1, 0.2, 0.02), "written", 9),
        Mark("main.typ", 40, 1, (0.3, 0.1, 0.2, 0.02), "written", 9),
    ]
    got = lines_at_box(marks, 1, (0.1, 0.1, 0.205, 0.02))
    assert got == ("main.typ", 3, 3, 1.0, None)


places = st.tuples(st.sampled_from(["main.typ", "t.typ"]), st.integers(1, 90))
hows = st.sampled_from(["written", "handed", "called", "beside"])
drags = st.lists(st.tuples(places, st.integers(0, 60), hows, st.none() | places), min_size=1, max_size=9)


@given(drags)
def test_an_answer_holds_what_it_does_not_warn_of(drag):
    """Whatever a box holds: a sure answer has to do with every mark that prints letters, the range never ends on a line
    that nothing held names, and the line said to be left out is outside it."""
    marks = [mark(line, n, how, other, file, i) for i, ((file, line), n, how, other) in enumerate(drag)]
    got = lines_at_box(marks, 1, ALL)
    if got is None:
        return
    named = {p for m in marks for p in ((m.file, m.line), m.other) if p is not None}
    assert (got.file, got.lo) in named and (got.file, got.hi) in named
    assert 0 <= got.share <= 1
    if got.also is not None:
        assert got.share < 1 and not got.lo <= got.also <= got.hi
    if got.share == 1:
        inside = [
            m
            for m in marks
            if any(p and p[0] == got.file and got.lo <= p[1] <= got.hi for p in ((m.file, m.line), m.other))
        ]
        near = {m.other for m in inside}
        for m in marks:
            assert (
                m in inside
                or m.letters == 0
                or m.how == "beside"
                or (m.how == "called" and (m.letters < 3 or (m.file, m.line) in near))
            )


@given(st.integers(1, 80), st.lists(st.integers(0, NEAR), min_size=1, max_size=6))
def test_a_run_of_near_lines_is_one_sure_range(first, steps):
    """The lines of one paragraph, blank ones between them or not, are answered whole."""
    lines = [first]
    for step in steps:
        lines.append(lines[-1] + step)
    assert answer(*(mark(n) for n in lines)) == ("main.typ", lines[0], lines[-1], 1.0, None)


ROW = ["main.typ", 2, 1, 0.1, 0.1, 0.4, 0.1]


def parsed(origins):
    """The marks of a map of one row with this said of it."""
    return typst_parse.parse({"version": 1, "pages": 1, "marks": [ROW], "origins": origins}, FILES)[1]


def test_a_map_says_how_each_line_was_found():
    """What stands beside the rows reaches the marks; a map of an earlier helper has none and is read as before."""
    assert parsed([["handed", 7, ["t.typ", 3]]])[0][4:] == ("handed", 7, ("t.typ", 3))
    old = typst_parse.parse({"version": 1, "pages": 1, "marks": [ROW]}, FILES)[1]
    assert old == [Mark("main.typ", 2, 1, (0.1, 0.1, 0.4, 0.1))]


@pytest.mark.parametrize(
    "origins",
    [
        [],
        "written",
        [["written", 7]],
        [["guessed", 7, None]],
        [[["written"], 7, None]],
        [["written", -1, None]],
        [["written", True, None]],
        [["written", 7, ["t.typ"]]],
        [["written", 7, ["t.typ", 91]]],
        [["written", 7, ["../t.typ", 1]]],
        [["written", 7, ["data.csv", 1]]],
    ],
)
def test_an_origin_that_cannot_be_rejects_the_map(origins):
    """Like a row of the map, what is said of it is not taken in part."""
    with pytest.raises(ValueError):
        parsed(origins)


def test_the_second_line_is_in_the_files_own_numbers_too():
    """A form feed ends a line for Typst alone: both lines of a row move."""
    files = {"main.typ": ["a\x0cb", "c"]}
    data = {"version": 1, "pages": 1, "marks": [["main.typ", 3, 1, 0.1, 0.1, 0.4, 0.1]]}
    got = typst_parse.in_source_lines({**data, "origins": [["handed", 1, ["main.typ", 3]]]}, files)
    assert (got["marks"][0][1], got["origins"]) == (2, [["handed", 1, ["main.typ", 2]]])
    assert typst_parse.parse(got, files)[1][0].other == ("main.typ", 2)


def test_the_boxes_of_a_line_hold_what_it_prints_and_what_it_writes(tmp_path):
    """The pin on `title: "..."` is drawn over the title, and the pin on the template's line that prints it too."""
    data = {"version": 1, "pages": 1, "marks": [ROW], "origins": [["handed", 7, ["t.typ", 3]]]}
    (tmp_path / typst_parse.MAP_NAME).write_text(json.dumps(data))
    geometry = LineMapGeometry(Path("/src"), tmp_path)
    box = ((1, (0.1, 0.1, 0.4, 0.1)),)
    assert geometry.boxes(Path("/src/main.typ"), 2, 2) == box
    assert geometry.boxes(Path("/src/t.typ"), 1, 3) == box
    assert geometry.boxes(Path("/src/t.typ"), 4, 9) == ()


def test_an_error_behind_a_character_only_typst_ends_a_line_at_has_the_line_of_the_file() -> None:
    """Typst counts one line more from there on; a line past the file's last is left as it was printed."""
    files = {"main.typ": ['#include "b.typ"'], "b.typ": ["one\u2028still one", "two"]}
    errors = typst_parse.errors("b.typ:3: unknown variable\nb.typ:9: more\nmain.typ:1: here\n", files, "main.typ")
    assert [(error["line"], error["msg"]) for error in errors] == [
        (2, "b.typ: unknown variable"),
        (9, "b.typ: more"),
        (1, "here"),
    ]
