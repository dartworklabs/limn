"""read_pages: which line TeX was reading as each page left, read from the tags and the nesting of a SyncTeX file.

The files here are written by hand in the shape the three engines write; the real ones are built by
src/limn/pins/location/tests/test_page_leaves_tex.py.

Run: uv run pytest -q src/limn/platform/tests/test_synctex_pages.py
"""

import gzip

import pytest
from hypothesis import given, settings, strategies as st

from limn.platform.synctex import PageShipped, PagesRecord, read_pages

from helpers_cpu import within_cpu

MAIN = "/copy/./main.tex"
HEAD = f"SyncTeX Version:1\nInput:1:{MAIN}\nInput:2:/copy/./part.tex\nOutput:pdf\nContent:\n!120\n"


def sheet(number, body, line=40, tag=1):
    """Page `number` leaving at `line` of input `tag`: a sheet, a foot and the body box holding `body`, whose @ stands
    for the page's own tag and line."""
    own = f"{tag},{line}"
    text = f"{{{number}\n[@:0,0:9,9,0\n[@:1,1:8,7,0\n{body}]\n(@:1,8:8,1,0\nx@:1,8\n)\n]\n!99\n}}{number}\n"
    return text.replace("@", own)


def two_columns(right):
    """The body LaTeX sets two columns in, for `sheet`: each column in a horizontal box of one around both, the left one
    made when it was full, at an earlier line, and the right one, holding `right`, as the page leaves."""
    left = "(@:1,1:4,7,0\n[1,33:1,1:4,7,0\n(1,30:1,2:4,1,0\n)\n]\n)\n"
    return f"(@:1,1:8,7,0\n{left}(@:5,1:4,7,0\n[@:5,1:4,7,0\n{right}]\n)\n)\n"


def shipped(tmp_path, text):
    """The lines the pages left at (read_pages) of a SyncTeX file holding `text`."""
    path = tmp_path / "main.synctex.gz"
    path.write_bytes(gzip.compress(text.encode()))
    return read_pages(path).shipped


def test_a_page_of_earlier_text_leaves_at_the_line_being_read(tmp_path):
    """The outermost box carries the line, and a body of boxes made earlier holds none of its text."""
    pages = sheet(1, "(1,30:1,2:8,1,0\nx1,28:1,2\n)\n(1,30:1,3:8,1,0\n)\n") + sheet(2, "(1,60:1,2:8,1,0\n)\n", line=71)
    assert shipped(tmp_path, HEAD + pages) == (PageShipped(1, MAIN, 40, False), PageShipped(2, MAIN, 71, False))


def test_the_lines_that_a_record_of_any_kind_names_are_told_by_input(tmp_path):
    """A box, a kern, a formula's edge or a glue: `synctex view` answers for those lines alone with what they print."""
    path = tmp_path / "main.synctex.gz"
    body = "(1,30:1,2:8,1,0\nk1,28:1,2:3\n$1,29:2,2\n)\n(2,7:1,3:8,1,0\ng2,9:1,3\n)\n"
    path.write_bytes(gzip.compress((HEAD + sheet(1, body)).encode()))
    assert read_pages(path).lines == {MAIN: (28, 29, 30, 40), "/copy/./part.tex": (7, 9)}


def test_a_record_of_the_page_inside_an_earlier_line_is_not_its_text(tmp_path):
    """LuaTeX tags a kern inside the printed lines with the page's own line; the boxes stay the earlier lines'."""
    assert shipped(tmp_path, HEAD + sheet(1, "(1,30:1,2:8,1,0\nk@:1,2:3\n$@:2,2\n)\n")) == (
        PageShipped(1, MAIN, 40, False),
    )


@pytest.mark.parametrize(
    "body",
    [
        "(1,30:1,2:8,1,0\n)\n(@:1,3:8,1,0\nx@:1,3\n)\n",  # a printed line made at that line, after an earlier one
        two_columns("(@:5,2:4,1,0\n)\n"),  # a right column that is all of that line's making
        "(@:1,2:8,1,0\nx@:1,2\n)\n",  # nothing on the page but that line's text
    ],
)
def test_a_page_that_holds_text_of_the_line_says_so(tmp_path, body):
    """Text of the line being read stands in a box made at that line, beside or without the boxes made earlier."""
    assert shipped(tmp_path, HEAD + sheet(1, body)) == (PageShipped(1, MAIN, 40, True),)


def test_the_boxes_two_columns_are_put_together_with_are_the_pages_own(tmp_path):
    """The boxes around the columns and the right column are made as the page leaves, and hold only earlier text."""
    columns = two_columns("(1,35:5,2:4,1,0\n)\n(1,36:5,3:4,1,0\n)\n")
    assert shipped(tmp_path, HEAD + sheet(1, columns)) == (PageShipped(1, MAIN, 40, False),)


def test_a_page_leaves_at_a_line_of_the_input_being_read(tmp_path):
    """A page that leaves while an included file is read is named with that file."""
    assert shipped(tmp_path, HEAD + sheet(3, "(1,30:1,2:8,1,0\n)\n", line=5, tag=2)) == (
        PageShipped(3, "/copy/./part.tex", 5, False),
    )


def test_a_page_that_tells_no_order_is_left_out(tmp_path):
    """A file read twice has two numbers and one name, so its lines tell no order; a page with no box, one that never
    ends and one of an input the file does not name are left out too, and the page beside them is not."""
    twice = f"Input:7:{MAIN}\n"
    good = sheet(4, "(2,3:1,2:8,1,0\n)\n", line=9, tag=2)
    odd = sheet(1, "", line=8) + "{2\n}2\n" + sheet(3, "", tag=33)
    unfinished = sheet(5, "", tag=2).partition("\n!99")[0]
    assert shipped(tmp_path, HEAD + twice + odd + good + unfinished) == (PageShipped(4, "/copy/./part.tex", 9, False),)


def gaps(tmp_path, text):
    """The blank between the lines of each page (read_pages) of a SyncTeX file holding `text`."""
    path = tmp_path / "main.synctex.gz"
    path.write_bytes(gzip.compress(text.encode()))
    return dict(read_pages(path).line_gaps)


def lines_at(*placed):
    """Printed lines of a column, for `sheet`, each (baseline, height, depth) in PDF points."""
    return "".join(
        "(1,30:0,%d:9,%d,%d\nx1,30:0,0\n)\n" % tuple(round(value * 65781.76) for value in line) for line in placed
    )


def test_the_blank_between_a_pages_lines_is_its_middle_one(tmp_path):
    """From a line's lowest edge to the next one's top. One large blank (a paragraph skip) does not move it, a box of
    no size beside a line and the touching rows of a table are not counted, and each page has its own."""
    text = lines_at((20, 7, 2), (32, 7, 2), (44, 7, 2), (80, 7, 2)).replace("(1,30", "(1,30:0,0:0,0,0\n)\n(1,30", 1)
    rows = "[1,30:0,0:9,9,0\n" + lines_at(*((200 + 12 * row, 8.5, 3.5) for row in range(9))) + "]\n"
    found = gaps(tmp_path, HEAD + sheet(1, text + rows) + sheet(2, lines_at((20, 7, 2), (30, 7, 2))))
    assert found == {1: pytest.approx(3, abs=0.01), 2: pytest.approx(1, abs=0.01)}


def test_overlapping_lines_leave_no_blank_and_one_line_tells_none(tmp_path):
    """Lines set closer than their height give 0; a page with a single line has no entry."""
    crowded = sheet(1, lines_at((20, 7, 2), (28, 7, 2))) + sheet(2, lines_at((20, 7, 2)))
    assert gaps(tmp_path, HEAD + crowded) == {1: 0}


def test_the_blank_follows_the_files_magnification(tmp_path):
    """A document set with \\mag records its sizes before the enlargement."""
    text = HEAD.replace("Output:pdf\n", "Output:pdf\nMagnification:2000\nUnit:1\n")
    assert gaps(tmp_path, text + sheet(1, lines_at((20, 7, 2), (32, 7, 2)))) == {1: pytest.approx(6, abs=0.01)}


def test_a_file_that_is_not_synctexs_tells_nothing(tmp_path):
    """Missing, not gzip and cut short: no page is answered, never the pages before the damage."""
    path = tmp_path / "main.synctex.gz"
    whole = gzip.compress((HEAD + sheet(1, "(1,30:1,2:8,1,0\n)\n")).encode())
    assert read_pages(path) == PagesRecord()
    for raw in (b"SyncTeX Version:1\n", whole[:-12]):
        path.write_bytes(raw)
        assert read_pages(path) == PagesRecord()


def sides(tmp_path, body):
    """The boxes recorded at their right edge (PagesRecord.from_right) of a SyncTeX file whose one page holds `body`."""
    path = tmp_path / "main.synctex.gz"
    path.write_bytes(gzip.compress((HEAD.replace("Output", "Unit:65781\nOutput") + sheet(1, body)).encode()))
    return [tuple(round(number) for number in box) for box in read_pages(path).from_right.get(1, ())]


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("(1,30:90,20:80,8,2\nx1,30:70,20\ng1,30:10,20\n)\n", [(22, 90, 80)]),
        ("(1,30:10,20:80,8,2\nx1,30:30,20\ng1,30:90,20\n)\n", []),
        ("(1,30:10,20:80,8,2\n(1,30:2,20:6,8,2\nx1,30:4,20\n)\nx1,30:30,20\n)\n", []),
        ("(1,30:90,20:80,8,2\n(1,30:90,20:9,8,2\nx1,30:86,20\n)\nx1,30:70,20\n)\n", [(22, 90, 80), (22, 90, 9)]),
        ("(1,30:10,20:80,8,2\nh1,30:10,20:80,8,2\n)\nx1,30:4,20\n", []),
    ],
    ids=["from the right", "from the left", "a list's label", "a box in a box", "nothing beside its edge"],
)
def test_a_box_is_recorded_at_its_right_edge_when_all_of_it_stands_left_of_there(tmp_path, body, expected):
    """A box laid from the left has something right of its place, whatever hangs out on the left of it."""
    assert sorted(sides(tmp_path, body), reverse=True) == expected


def test_no_box_is_missed_where_the_file_is_read_in_blocks(tmp_path):
    """The file is read a mebibyte at a time, and a block may end inside a box."""
    row = "(1,30:90,20:80,8,2\ng1,30:90,20\nh1,30:90,20:9,0,0\nx1,30:70,20\n)\n"
    assert len(sides(tmp_path, row * 40000)) == 40000


def test_boxes_nested_thousands_deep_are_read_a_few_times_over_at_most(tmp_path):
    """Each of such boxes holds all that stands in the ones inside it: told one by one, 4,000 of them took five seconds."""
    deep = 6000
    with within_cpu(2):
        sides(tmp_path, "(1,30:90,20:80,8,2\n" * deep + "x1,30:70,20\n" + ")\n" * deep)


LINES = st.sampled_from(
    ["{1", "}1", "{2", "}2", "[1,4:0,0:0,0,0", "(1,4:0,0:0,0,0", "(1,3:0,0:0,0,0", "]", ")", "x1,4:0,0"]
)


@given(st.lists(LINES | st.text(max_size=8), max_size=40))
@settings(max_examples=200, deadline=None)
def test_any_order_of_lines_is_answered_and_never_raises(tmp_path_factory, lines):
    """Boxes that never close, close twice or stand outside a page: each page is answered at most once per start, and
    always with a line the file holds."""
    got = shipped(tmp_path_factory.mktemp("any"), HEAD + "\n".join(lines) + "\n")
    assert len(got) <= sum(line.startswith("{") for line in "\n".join(lines).splitlines())
    assert all(left.name == MAIN and left.line in (3, 4) for left in got)


@pytest.mark.parametrize(
    ("unit", "line"), [("9" * 310, 40), ("1", "9" * 4301)], ids=["a unit", "a line no number is read from"]
)
def test_a_file_with_a_number_that_no_page_has_tells_nothing(tmp_path, unit, line):
    """It is damaged, and answered as any other file that is not SyncTeX's."""
    head = HEAD.replace("Output", f"Unit:{unit}\nOutput")
    path = tmp_path / "main.synctex.gz"
    path.write_bytes(gzip.compress((head + sheet(1, lines_at((20, 7, 2), (32, 7, 2)), line=line)).encode()))
    assert read_pages(path) == PagesRecord()


def test_an_input_is_told_with_the_page_that_left_before_it_was_opened(tmp_path):
    """Each time TeX opened it; and a build that read the class beamer is a deck."""
    path = tmp_path / "main.synctex.gz"
    line = "(1,30:1,2:8,1,0\n)\n"
    again = "Input:3:/copy/./part.tex\n"
    path.write_bytes(gzip.compress((HEAD + sheet(1, line) + sheet(2, line) + again + sheet(3, line)).encode()))
    record = read_pages(path)
    assert record.opened == ((MAIN, 0), ("/copy/./part.tex", 0), ("/copy/./part.tex", 2))
    assert not record.is_deck
    path.write_bytes(gzip.compress((HEAD + "Input:4:/tex/beamer/beamer.cls\n").encode()))
    assert read_pages(path).is_deck
