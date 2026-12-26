"""synctex_record: a page of a SyncTeX file as the tree of its nodes, and what each says of the text beside it
(docs/adr/0107-lines-by-reading-order.md, the model's second and third assumption).

Run: uv run pytest -q src/limn/platform/tests/test_synctex_record.py
"""

import gzip
from pathlib import Path

import pytest

from limn.platform import synctex_record
from limn.platform.page_nodes import PageRecord
from limn.platform.synctex_record import page_record

HEAD = "SyncTeX Version:1\nInput:1:/copy/main.tex\nMagnification:1000\nUnit:1\nX Offset:0\nY Offset:0\nContent:\n"
SP = 65781.76  # SyncTeX's units in a point of the page
# Two boxes with a kern between them, as each engine records it: at its end or at its beginning.
KERNED = "(1,3:0,0:9000000,655360,0\nh1,3:0,0:1310720,655360,0\nk1,3:{at},0:655360\nh1,3:1966080,0:1310720,655360,0\n)"


def record(tmp_path: Path, *pages: str, page: int = 1, head: str = HEAD) -> PageRecord | None:
    """The record of a page of a build whose SyncTeX file holds these pages, each put out at line 9 times its number."""
    sheets = "".join(
        f"{{{number}\n[1,{9 * number}:0,0:39468956,52625274,0\n{text}\n]\n}}{number}\n"
        for number, text in enumerate(pages, 1)
    )
    (tmp_path / "main.synctex.gz").write_bytes(gzip.compress((head + sheets + "Postamble:\n").encode()))
    return page_record(tmp_path / "main.pdf", page)


def test_a_page_is_the_tree_of_its_boxes(tmp_path):
    """Each node hangs under the box it is in, with its line and its place in points."""
    got = record(tmp_path, "(1,3:657818,1315635:6578176,526254,131564\ng1,4:1315635,1315635\n)\n(1,5:0,0:9,9,0\n)")
    assert got is not None
    sheet, row, glue, last = got.nodes
    assert (row.parent, glue.parent, sheet.kids, row.kids) == (sheet, row, [row, last], [glue])
    assert (row.kind, row.line, glue.kind, glue.line) == ("(", 3, "g", 4)
    assert (row.h, row.v, row.w, row.up, row.down) == pytest.approx((10, 20, 100, 8, 2), abs=0.001)
    assert got.names == {1: "/copy/main.tex"} and got.shipped == (1, 9)


def test_a_node_of_the_line_the_page_left_at_says_nothing_of_its_text(tmp_path):
    """It may have been made as the page was put out; any other says when it was."""
    got = record(tmp_path, "(1,9:0,0:9,9,0\ng1,4:9,0\ng1,9:9,0\n)")
    assert got is not None
    assert [(node.line, node.late) for node in got.nodes] == [(9, True), (9, True), (4, False), (9, True)]


@pytest.mark.parametrize("at", [1310720, 1966080], ids=["LuaTeX, where it begins", "pdfTeX, where it ends"])
def test_a_kern_ends_at_one_place_whichever_end_the_engine_records(tmp_path, at):
    """A kern right behind a box tells by the end of that box which of its ends is recorded."""
    got = record(tmp_path, KERNED.format(at=at))
    assert got is not None
    (kern,) = [node for node in got.nodes if node.kind == "k"]
    assert kern.h == pytest.approx(1966080 / SP, abs=0.001)
    assert not kern.late


def test_no_kern_is_trusted_in_a_file_that_leaves_some_unset(tmp_path):
    """LuaTeX writes what stood in memory for a kern whose line it never set; one of line 0 gives the file away."""
    got = record(tmp_path, "(1,3:0,0:9,9,0\nk1,4:9,0:1\nk1,0:9,0:1\ng1,4:9,0\n)")
    assert got is not None
    assert [(node.kind, node.late) for node in got.nodes[2:]] == [("k", True), ("k", True), ("g", False)]


def test_the_lines_the_pages_around_it_left_at_stand_the_nearest_first(tmp_path):
    """The pages before and after bound what this one holds."""
    got = record(tmp_path, *["(1,3:0,0:9,9,0\n)"] * 4, page=3)
    assert got is not None
    assert (got.before, got.after) == (((1, 18), (1, 9)), ((1, 36),))


def test_a_page_moved_or_magnified_by_the_file_is_measured_as_it_says(tmp_path):
    """The unit of the head applies to every node, the magnification to what TeX set and not to the offsets."""
    head = HEAD.replace("Magnification:1000", "Magnification:500").replace("X Offset:0", "X Offset:657818")
    head = head.replace("Unit:1", "Unit:4").replace("Y Offset:0", "Y Offset:1315635")
    got = record(tmp_path, "(1,3:657818,0:657818,9,0\n)", head=head)
    assert got is not None
    assert (got.nodes[1].h, got.nodes[1].v, got.nodes[1].w) == pytest.approx((60, 80, 20), abs=0.001)


def test_the_origin_of_a_magnified_page_stays_an_inch_from_its_edges(tmp_path):
    """A jsbook of 12pt, as TeX writes it: what stands at the origin is 72 points from the left and the top of the sheet,
    and what stands an inch from there, 86.4."""
    inch = 4736287  # as every engine that writes a DVI file gives the offsets
    head = HEAD.replace("Magnification:1000", "Magnification:1200").replace("Offset:0", "Offset:%d" % inch)
    got = record(tmp_path, "(1,3:0,0:9,9,0\n)\n(1,3:%d,%d:9,9,0\n)" % (inch, inch), head=head)
    assert got is not None
    at = [(node.h, node.v) for node in got.nodes if node.kind == "("]
    assert at == [pytest.approx((72, 72), abs=0.01), pytest.approx((158.4, 158.4), abs=0.01)]


def test_a_page_longer_than_a_stretch_of_the_file_that_is_read_at_once_is_whole(tmp_path):
    """The file is read by stretches; the page's nodes are all there, and those of the pages around it are not."""
    many = "(1,3:0,0:9,9,0\n" + "g1,4:123456789,123456789\n" * 60_000 + ")"
    got = record(tmp_path, many, many, "(1,3:0,0:9,9,0\n)", page=2)
    assert got is not None and len(got.nodes) == 60_002
    assert (got.before, got.after) == (((1, 9),), ((1, 27),))


def test_a_page_of_more_nodes_than_are_read_has_no_tree(tmp_path, monkeypatch):
    """A plot drawn point by point would take too long; the page is asked by points then."""
    monkeypatch.setattr(synctex_record, "PAGE_RECORDS_MAX", 5)
    assert record(tmp_path, "(1,3:0,0:9,9,0\n)") is not None
    assert record(tmp_path, "(1,3:0,0:9,9,0\n" + "g1,4:9,9\n" * 5 + ")") is None


def test_what_is_no_record_of_the_page_is_none(tmp_path):
    """No file, a page the file does not hold, one that is cut off, and bytes that are no SyncTeX file."""
    assert page_record(tmp_path / "none.pdf", 1) is None
    assert record(tmp_path, "(1,3:0,0:9,9,0\n)", page=2) is None
    (tmp_path / "main.synctex.gz").write_bytes(gzip.compress((HEAD + "{1\n[1,9:0,0:9,9,0\n").encode()))
    assert page_record(tmp_path / "main.pdf", 1) is None
    (tmp_path / "main.synctex.gz").write_bytes(b"no gzip")
    assert page_record(tmp_path / "main.pdf", 1) is None


@pytest.mark.parametrize(
    ("head", "row"),
    [
        (HEAD.replace("Unit:1", "Unit:" + "9" * 310), "(1,3:0,0:9,9,0\n)"),
        (HEAD, "(1,3:" + "9" * 310 + ",0:9,9,0\n)"),
        (HEAD.replace("Unit:1", "Unit:1" + "0" * 200), "(1,3:1" + "0" * 200 + ",0:9,9,0\n)"),
        (HEAD, "(1," + "9" * 4301 + ":0,0:9,9,0\n)"),
        (HEAD, "(" + "9" * 4301 + ",3:0,0:9,9,0\n)"),
        (HEAD.replace("Unit:1", "Unit:" + "9" * 4301), "(1,3:0,0:9,9,0\n)"),
    ],
    ids=["a unit", "a coordinate", "one times the other", "a line", "an input", "a unit no number is read from"],
)
def test_a_file_with_a_number_that_no_page_has_is_not_synctexs(tmp_path, head, row):
    """A damaged file is answered as one that is not there, whatever digits it holds."""
    assert record(tmp_path, row, head=head) is None
