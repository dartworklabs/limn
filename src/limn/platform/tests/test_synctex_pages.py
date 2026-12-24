"""pages_shipped: which line TeX was reading as each page left, read from the tags and the nesting of a SyncTeX file.

The files here are written by hand in the shape the three engines write; the real ones are built by
src/limn/pins/location/tests/test_page_leaves_tex.py.

Run: uv run pytest -q src/limn/platform/tests/test_synctex_pages.py
"""

import gzip

import pytest
from hypothesis import given, settings, strategies as st

from limn.platform.synctex import PageShipped, pages_shipped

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
    """pages_shipped of a SyncTeX file holding `text`."""
    path = tmp_path / "main.synctex.gz"
    path.write_bytes(gzip.compress(text.encode()))
    return pages_shipped(path)


def test_a_page_of_earlier_text_leaves_at_the_line_being_read(tmp_path):
    """The outermost box carries the line, and a body of boxes made earlier holds none of its text."""
    pages = sheet(1, "(1,30:1,2:8,1,0\nx1,28:1,2\n)\n(1,30:1,3:8,1,0\n)\n") + sheet(2, "(1,60:1,2:8,1,0\n)\n", line=71)
    assert shipped(tmp_path, HEAD + pages) == (PageShipped(1, MAIN, 40, False), PageShipped(2, MAIN, 71, False))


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


def test_a_file_that_is_not_synctexs_tells_nothing(tmp_path):
    """Missing, not gzip and cut short: no page is answered, never the pages before the damage."""
    path = tmp_path / "main.synctex.gz"
    whole = gzip.compress((HEAD + sheet(1, "(1,30:1,2:8,1,0\n)\n")).encode())
    assert pages_shipped(path) == ()
    for raw in (b"SyncTeX Version:1\n", whole[:-12]):
        path.write_bytes(raw)
        assert pages_shipped(path) == ()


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
