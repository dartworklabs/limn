"""The forward SyncTeX call reads the tool's records faithfully and answers nothing when the tool fails, the name it
selects a file by holds through a symlinked checkout, a page of no size is answered with no boxes, and a range that
opens and closes one environment is answered without asking its own \\begin and \\end lines."""

import gzip
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from limn.pins.location import source
from limn.pins.location.mark_boxes import BOX_LIMIT
from limn.pins.location.rotation_values import PageFrame, TurnedPage

SAMPLE = "Output:x.pdf\nPage:2\nx:144.0\ny:218.4\nh:72.0\nv:220.4\nW:228.6\nH:8.86\n"

# Captured from the real `synctex view` (version 1.5) for one body line of a two-column article.
# The Output path is shortened; the line order, field order and trailing lines are as printed.
REAL = """This is SyncTeX command line utility, version 1.5
SyncTeX result begin
Output:/tmp/main.pdf
Page:1
x:112.404106
y:421.644287
h:71.999985
v:423.581451
W:228.642578
H:8.855677
before:
offset:-1
middle:
after:
Output:/tmp/main.pdf
Page:1
x:91.676262
y:433.599457
h:71.999985
v:435.536621
W:228.642578
H:8.855677
before:
offset:-1
middle:
after:
SyncTeX result end
"""


def stub_output(monkeypatch, stdout):
    monkeypatch.setattr(source.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=stdout))


def test_synctex_view_reads_page_and_box(monkeypatch):
    stub_output(monkeypatch, SAMPLE)
    assert source.synctex_view(Path("x.pdf"), "x.tex", 30) == [(2, 72.0, 211.54, 228.6, 8.86)]


def test_synctex_view_is_empty_when_the_tool_is_missing(monkeypatch):
    def boom(*a, **k):
        raise FileNotFoundError

    monkeypatch.setattr(source.subprocess, "run", boom)
    assert source.synctex_view(Path("x.pdf"), "x.tex", 30) == []


def test_synctex_view_is_empty_when_the_tool_times_out(monkeypatch):
    def slow(*a, **k):
        raise subprocess.TimeoutExpired("synctex", 10)

    monkeypatch.setattr(source.subprocess, "run", slow)
    assert source.synctex_view(Path("x.pdf"), "x.tex", 30) == []


def test_synctex_view_returns_real_records_in_printed_order_with_top_edge(monkeypatch):
    stub_output(monkeypatch, REAL)
    boxes = source.synctex_view(Path("main.pdf"), "main.tex", 7)
    assert boxes == [
        (1, 71.999985, pytest.approx(414.725774), 228.642578, 8.855677),
        (1, 71.999985, pytest.approx(426.680944), 228.642578, 8.855677),
    ]
    assert boxes[0][2] < boxes[1][2]


def test_synctex_view_keeps_records_out_of_document_order(monkeypatch):
    later_first = REAL.replace("v:423.581451", "v:999.0", 1)
    stub_output(monkeypatch, later_first)
    ys = [b[2] for b in source.synctex_view(Path("main.pdf"), "main.tex", 7)]
    assert ys == pytest.approx([990.144323, 426.680944])


def test_synctex_view_is_empty_for_a_line_with_no_boxes(monkeypatch):
    stub_output(
        monkeypatch, "This is SyncTeX command line utility, version 1.5\nSyncTeX result begin\nSyncTeX result end\n"
    )
    assert source.synctex_view(Path("main.pdf"), "main.tex", 3) == []


def test_synctex_view_skips_a_record_missing_a_field_and_keeps_its_neighbour(monkeypatch):
    broken = "Output:x.pdf\nPage:1\nx:1\ny:2\nh:72.0\nv:100.0\nW:50.0\n"  # no H
    stub_output(monkeypatch, broken + SAMPLE)
    assert source.synctex_view(Path("x.pdf"), "x.tex", 30) == [(2, 72.0, 211.54, 228.6, 8.86)]


def test_synctex_view_skips_a_record_with_an_unparsable_number(monkeypatch):
    broken = "Output:x.pdf\nPage:1\nh:72.0\nv:oops\nW:50.0\nH:8.0\n"
    stub_output(monkeypatch, broken + SAMPLE)
    assert source.synctex_view(Path("x.pdf"), "x.tex", 30) == [(2, 72.0, 211.54, 228.6, 8.86)]


@pytest.mark.parametrize("field", ("h", "v", "W", "H"))
@pytest.mark.parametrize("text", ("inf", "-inf", "nan"))
def test_synctex_view_skips_a_record_whose_coordinate_is_not_finite(monkeypatch, field, text):
    """float() takes "inf" and "nan", and a box reaches the wire through json.dumps with Python's defaults
    (limn.web.reply.json_reply), which writes NaN and Infinity. One such record would make the whole body invalid
    JSON, so the viewer's JSON.parse throws and every pin of that read is lost, not just this box. TeX dimensions are
    bounded, so the real tool prints no such record - but every other number on this wire is guarded."""
    fields = {"Page": "1", "h": "72.0", "v": "100.0", "W": "50.0", "H": "8.0"}
    fields[field] = text
    broken = "Output:x.pdf\n" + "".join("%s:%s\n" % pair for pair in fields.items())
    stub_output(monkeypatch, broken + SAMPLE)
    assert source.synctex_view(Path("x.pdf"), "x.tex", 30) == [(2, 72.0, 211.54, 228.6, 8.86)]


def test_build_copy_name_is_the_file_inside_the_build_copy(tmp_path):
    """A file below the build root is selected by its path inside the copy, which is the name the build recorded."""
    src, build = tmp_path / "ms", tmp_path / "state" / "build"
    (src / "sections").mkdir(parents=True)
    file = src / "sections" / "part.tex"
    file.write_text("x", encoding="utf-8")
    assert source.build_copy_name(build, src, file) == str(build / "sections" / "part.tex")


def test_build_copy_name_reaches_through_a_symlinked_checkout(tmp_path):
    """The build root as the run registered it may be a link to where the files are (a temporary folder under
    macOS's /var -> /private/var): both sides of the prefix test are resolved, so the name SyncTeX knows is still
    found. Without that the file falls back to its checkout path, SyncTeX is asked for a name no build recorded, and
    the mark vanishes with no signal while the pick itself still answers lines."""
    real, build = tmp_path / "real", tmp_path / "state" / "build"
    (real / "sections").mkdir(parents=True)
    file = real / "sections" / "part.tex"
    file.write_text("x", encoding="utf-8")
    link = tmp_path / "link"
    link.symlink_to(real)
    assert source.build_copy_name(build, link, file) == str(build / "sections" / "part.tex")
    assert source.build_copy_name(build, real, link / "sections" / "part.tex") == str(build / "sections" / "part.tex")


def test_build_copy_name_falls_back_to_the_checkout_path_outside_the_build_root(tmp_path):
    """The copy holds the build root's tree, so a file beside that root has no name in it: the checkout path is the
    closest name there is, and losing a mark is a smaller cost than failing the pick."""
    src, build = tmp_path / "ms", tmp_path / "state" / "build"
    src.mkdir(parents=True)
    beside = tmp_path / "shared.tex"
    beside.write_text("x", encoding="utf-8")
    assert source.build_copy_name(build, src, beside) == str(beside)


def test_boxes_for_range_answers_nothing_when_no_page_has_a_size(monkeypatch):
    """A page width or height of zero means a broken page list, not a mark to draw: every other box path fails soft,
    so a build whose pages all read that way answers no boxes instead of dividing - and spawns no process to do it."""
    calls = []
    monkeypatch.setattr(source, "synctex_view", lambda *a: calls.append(a) or [])
    for pages in ([(0.0, 800.0)], [(600.0, 0.0)], [(-1.0, 800.0)], []):
        assert source.boxes_for_range(Path("main.pdf"), "main.tex", None, ["text"], 1, 1, pages, 8) == ()
    assert calls == []


def test_boxes_for_range_drops_the_boxes_of_a_page_it_has_no_size_for(monkeypatch):
    """SyncTeX names a page the page list does not size - a .synctex.gz older than the page images, a manifest that
    sized a page at zero: those boxes cannot become fractions of anything, so they are left out while the pages that
    do have a size still answer."""
    rows = [(1, 10.0, 20.0, 30.0, 10.0), (2, 10.0, 20.0, 30.0, 10.0), (3, 10.0, 20.0, 30.0, 10.0)]
    monkeypatch.setattr(source, "synctex_view", lambda *a: rows)
    pieces = source.boxes_for_range(Path("main.pdf"), "main.tex", None, ["text"], 1, 1, [(100.0, 100.0), (0.0, 0.0)], 8)
    assert [page for page, _ in pieces] == [1]


# ---------------------------------------------------------------- A range that is its own environment
#
# Measured over 810 `synctex view` rows and 12 floats of a real manuscript: every box that lay outside the float came
# from the float's own \begin{figure|table} or \end{figure|table} line and nothing else, because those two lines have
# no box of their own and are answered through the tool's ancestor search. Not asking them took all 12 floats to
# exactly one piece each, none of them on a page the float does not print on.

A4 = ((595.28, 841.89), (595.28, 841.89))
# A float as a manuscript writes one. A pin inside a float defaults to this whole environment, so the range's first
# line opens it and its last line closes it (tex_blocks.rung_ladder).
FLOAT = ["\\begin{table}", "cell one \\\\", "cell two \\\\", "cell three \\\\", "\\end{table}"]
# What the tool answers for those lines, in the measured shape: the rows print where the float prints (page 2) while
# the \begin and \end lines answer body lines of page 1, a page the float does not print on.
FLOAT_ROWS = {
    1: [(1, 56.69, 635.07, 481.89, 11.5)],
    2: [(2, 56.69, 100.0, 481.89, 11.5)],
    3: [(2, 56.69, 116.0, 481.89, 11.5)],
    4: [(2, 56.69, 132.0, 481.89, 11.5)],
    5: [(1, 56.69, 700.0, 481.89, 11.5)],
}
# The three rows as one piece: joined, grown by the 2.25 pt padding their 16 pt leading over 11.5 pt boxes gives.
THE_FLOAT = (54.44, 97.75, 486.39, 48.0)
# Three lines of a paragraph, 16 pt apart like the float's rows, so they answer the same one piece on page 1.
BODY_ROWS = {line: [(1, 56.69, 100.0 + 16.0 * (line - 1), 481.89, 11.5)] for line in (1, 2, 3)}
# Boxes no padding can join: three short boxes in three columns, far apart on one page.
SCATTER_ROWS = {2: [(1, 60.0, 100.0, 20.0, 8.0)], 3: [(1, 200.0, 300.0, 20.0, 8.0)], 4: [(1, 400.0, 500.0, 20.0, 8.0)]}
SCATTERED = ["\\begin{figure}", "Alpha.", "Beta.", "Gamma.", "\\end{figure}"]


def frac(x, y, w, h, page=A4[0]):
    """A box in points as boxes_for_range answers it: fractions of its own page."""
    page_w, page_h = page
    return (x / page_w, y / page_h, w / page_w, h / page_h)


def viewing(monkeypatch, rows):
    """Stub the forward pass with `rows` (line -> boxes) and answer the list the lines are recorded in, in the
    order SyncTeX was started for them, which is not fixed."""
    calls = []

    def view(pdf, tex, line):
        """Record the line asked for and answer its boxes."""
        calls.append(line)
        return list(rows.get(line, ()))

    monkeypatch.setattr(source, "synctex_view", view)
    return calls


def for_range(lines, lo, hi, limit=BOX_LIMIT):
    """boxes_for_range over `lines` as both the built and today's file, on a build of two A4 pages."""
    return source.boxes_for_range(Path("main.pdf"), "main.tex", None, lines, lo, hi, A4, limit)


def test_an_environment_range_does_not_ask_its_own_begin_and_end_lines(monkeypatch):
    """The range opens `table` on its first line and closes it on its last, so those two are its own delimiters: they
    carry no box of their own and the tool answers them through its ancestor search, with whatever stands where the
    \\begin stood in the source stream. Only the lines between them are asked."""
    calls = viewing(monkeypatch, FLOAT_ROWS)
    for_range(FLOAT, 1, 5)
    assert sorted(calls) == [2, 3, 4]


def test_an_environment_range_answers_no_piece_outside_the_environment(monkeypatch):
    """The same range as one piece, where the float prints. Asking the two delimiters would add the two body lines of
    page 1 they answer - a mark of three pieces, two of them on a page the float does not print on."""
    viewing(monkeypatch, FLOAT_ROWS)
    assert for_range(FLOAT, 1, 5) == ((2, pytest.approx(frac(*THE_FLOAT))),)


def test_a_range_inside_an_environment_asks_its_own_first_and_last_lines(monkeypatch):
    """The rule reads the range's own first and last line and never reaches outside it for an enclosing environment.
    A paragraph rung inside a float is the rows alone - compute_levels drops the \\begin and \\end lines from it - so
    its first and last line are rows, which are asked like any other, and it draws the float's own mark."""
    calls = viewing(monkeypatch, FLOAT_ROWS)
    pieces = for_range(FLOAT, 2, 4)
    assert sorted(calls) == [2, 3, 4]
    assert pieces == ((2, pytest.approx(frac(*THE_FLOAT))),)


def test_a_range_that_does_not_close_what_it_opens_asks_every_line(monkeypatch):
    """Three ranges that are not an environment's own: one closing an environment other than the one it opens, one
    that opens an environment and never closes it (half a float, typed by hand into the range box), and one running
    from the end of a float to the start of the next. None has a pair of delimiters to drop, so each is asked for all
    of its lines and answers the mark of all of them."""
    for lines in (
        ["\\begin{figure}", "Alpha one.", "\\end{table}"],
        ["\\begin{figure}", "Alpha one.", "Beta two."],
        ["\\end{figure}", "Alpha one.", "\\begin{figure}"],
    ):
        calls = viewing(monkeypatch, BODY_ROWS)
        pieces = for_range(lines, 1, 3)
        assert sorted(calls) == [1, 2, 3]
        assert pieces == ((1, pytest.approx(frac(*THE_FLOAT))),)


def test_a_range_of_delimiters_alone_answers_no_mark(monkeypatch):
    """An environment whose \\begin and \\end are all it has: dropping them leaves no line to ask, so the range gets
    no mark and the pin falls back to the rectangle that was dragged - the answer every box path gives when it has
    none. The two lines' own answer is the ancestor search's, which is what the rule exists to refuse."""
    calls = viewing(monkeypatch, FLOAT_ROWS)
    assert for_range(["\\begin{table}", "\\end{table}"], 1, 2) == ()
    assert calls == []


def test_a_one_line_environment_is_not_a_range_of_delimiters(monkeypatch):
    """A whole environment on one line is its own first and last line, but the line carries the content too: it is
    asked, because dropping it would leave the range with nothing and its boxes are the content's, not an ancestor's."""
    calls = viewing(monkeypatch, BODY_ROWS)
    assert for_range(["\\begin{figure}Alpha one.\\end{figure}"], 1, 1) != ()
    assert calls == [1]


def test_an_environment_range_gives_up_over_two_pieces(monkeypatch):
    """With the delimiters gone every float measured answers one piece, and a float that splits across a page break
    would answer two: more than two is scatter, and there the mark gives up rather than draw it. A body range keeps
    the wider limit of eight - the same three pieces are a mark for it."""
    viewing(monkeypatch, SCATTER_ROWS)
    assert for_range(SCATTERED, 1, 5) == ()
    assert len(for_range(SCATTERED, 2, 4)) == 3


def test_an_environment_range_answers_two_pieces(monkeypatch):
    """Two is the limit, not what it refuses: a float split across a page break still draws both of its pieces."""
    viewing(monkeypatch, {line: SCATTER_ROWS[line] for line in (2, 3)})
    assert len(for_range(SCATTERED, 1, 5)) == 2


def test_a_delimiter_line_that_also_carries_ink_is_still_asked(monkeypatch):
    """Dropping a delimiter is right only because it has no box of its own. A \\begin line carrying a header row, or
    an \\end line carrying a last row, has boxes of its own: it is asked. Dropped are a bare delimiter and one beside
    commands that print nothing (\\centering, a label, a space); a command not known to print nothing is asked."""
    rows = {line: [(1, 56.69, 100.0 + 16.0 * line, 481.89, 11.5)] for line in range(1, 6)}
    cases = (
        (["\\begin{tabular}{lcc} Alpha & Beta \\\\", "delta \\\\", "\\end{tabular}"], [1, 2]),
        (["\\begin{tabular}{lcc}", "delta \\\\", "last row \\\\ \\end{tabular}"], [2, 3]),
        (["\\begin{itemize}\\item First point", "Second.", "\\end{itemize}"], [1, 2]),
        (["\\begin{tabular}{lcc} Alpha \\\\", "delta \\\\", "last \\\\ \\end{tabular}"], [1, 2, 3]),
        (["\\begin{figure}[t]", "delta \\\\", "\\end{figure} % done"], [2]),
        (["\\begin{tabular}{lcc}", "delta \\\\", "\\end{tabular}"], [2]),
        (["\\begin{tabular}{@{}lcc@{}}", "delta \\\\", "\\end{tabular}"], [2]),
        (["\\begin{tabular}{p{3cm}c}", "delta \\\\", "\\end{tabular}"], [2]),
        (["\\begin{tabular}{p{\\dimexpr\\linewidth-2cm}c}", "delta \\\\", "\\end{tabular}"], [2]),
        (["\\begin{minipage}[t]{0.45\\textwidth} % c", "delta \\\\", "\\end{minipage}"], [2]),
        (["\\begin{tabular}{@{}lcc@{}} Alpha & Beta \\\\", "delta \\\\", "\\end{tabular}"], [1, 2]),
        (["\\begin{figure}[t]\\centering", "delta \\\\", "\\end{figure}"], [2]),
        (["\\begin{table}[t] \\small\\setlength{\\tabcolsep}{4pt}", "delta \\\\", "\\end{table}"], [2]),
        (["\\begin{figure}\\vspace{-2mm}\\captionsetup[figure]{font=small}", "delta", "\\end{figure}"], [2]),
        (["\\begin{table}[t]", "delta \\\\", "\\label{tab:a} \\vspace{1mm}\\end{table}"], [2]),
        (["\\begin{figure}[t]\\centering\\includegraphics{a}", "delta", "\\end{figure}"], [1, 2]),
        (["\\begin{figure}[t]\\centeringbox", "delta", "\\ourlegend\\end{figure}"], [1, 2, 3]),
        (["\\begin{equation}\\label{eq:a} a = b", "+ c", "\\end{equation}"], [1, 2]),
    )
    for lines, asked in cases:
        calls = viewing(monkeypatch, rows)
        for_range(lines, 1, 3)
        assert sorted(calls) == asked, lines


# ---------------------------------------------------------------- A range that starts with a list item

# LuaTeX's SyncTeX tags the last printed lines of a paragraph or an item with the line that ends them, and an \item line
# ends the one before it: `synctex view` answers an \item line with those lines as well as its own. Measured on a build
# of a manuscript class, a list's first item came back with the two printed lines of the paragraph above the list, and
# its second item with the first item's line, in these shapes; a plain article answers each later item with the last
# printed line of the item before it (test_paragraph_ends.RealLuaLatex).
ITEMS = [
    "The paragraph above the list, printed on two lines.",
    "\\begin{itemize}",
    "  \\item First item.",
    "  \\item Second item.",
    "\\end{itemize}",
]
PARAGRAPH = [(1, 54.51, 302.08, 486.0, 9.79), (1, 54.51, 318.0, 486.0, 8.71)]
FIRST_ITEM = [(1, 58.51, 336.02, 482.0, 8.69)]
SECOND_ITEM = [(1, 58.51, 354.98, 482.0, 9.87)]
ITEM_ROWS = {1: PARAGRAPH, 2: PARAGRAPH + FIRST_ITEM, 3: PARAGRAPH + FIRST_ITEM, 4: FIRST_ITEM + SECOND_ITEM}


def own_mark(monkeypatch, lines, lo, hi, rows):
    """The mark of lines lo..hi when the tool answers each line with `rows` - its own printed lines and no other -
    checked to be a mark at all, so an answer of none never passes for it."""
    viewing(monkeypatch, rows)
    pieces = for_range(lines, lo, hi)
    assert pieces
    return pieces


def test_an_items_mark_leaves_out_the_text_above_it(monkeypatch):
    """The first item alone and the second alone each draw the mark of their own printed lines: the paragraph's two
    lines that the first \\item line answers, and the first item's line that the second answers, are the text above
    the item and no part of it."""
    for lo, own in ((3, {3: FIRST_ITEM}), (4, {4: SECOND_ITEM})):
        expected = own_mark(monkeypatch, ITEMS, lo, lo, own)
        viewing(monkeypatch, ITEM_ROWS)
        assert for_range(ITEMS, lo, lo) == expected, lo


def test_a_lists_mark_leaves_out_the_paragraph_above_it(monkeypatch):
    """The whole list - its environment rung, asked without its own \\begin and \\end - draws its items alone, not the
    paragraph above the list that its first \\item line answers too. Two items in a row keep the first item's line
    that the second answers: it is the range's own, and only the text above the range's first line is left out."""
    expected = own_mark(monkeypatch, ITEMS, 3, 4, {3: FIRST_ITEM, 4: FIRST_ITEM + SECOND_ITEM})
    viewing(monkeypatch, ITEM_ROWS)
    assert for_range(ITEMS, 2, 5) == expected
    assert for_range(ITEMS, 3, 4) == expected


def test_a_paragraphs_mark_keeps_the_line_it_shares_with_the_line_above(monkeypatch):
    """Only a range that starts with an \\item line leaves anything out. A line in the middle of a paragraph starts on
    the printed line where the sentence above it ends, and that printed line is as much its own as the line above's."""
    lines = ["Alpha sentence that runs on", "Beta sentence that ends here.", "Gamma."]
    shared = (1, 56.0, 316.0, 480.0, 9.0)
    rows = {1: [(1, 56.0, 300.0, 480.0, 9.0), shared], 2: [shared, (1, 56.0, 332.0, 480.0, 9.0)]}
    expected = own_mark(monkeypatch, lines, 2, 2, {2: rows[2]})
    viewing(monkeypatch, rows)
    assert for_range(lines, 2, 2) == expected


def test_the_text_above_an_item_is_the_nearest_line_that_prints_words(monkeypatch):
    """Between an item and the text above it may stand lines that print no words - a comment, a blank line, the list's
    \\begin with its options, the \\end of a list nested in the item before. The text above is the nearest line past
    them: the paragraph before the list, the nested list's last item (not the outer item above it)."""
    above = [(1, 56.0, 300.0, 480.0, 9.0)]
    item = [(1, 62.0, 320.0, 474.0, 9.0)]
    cases = (
        (["The paragraph above.", "% a note", "", "\\begin{enumerate}[label=(\\alph*)]", "\\item The item."], 1),
        (
            [
                "\\item Outer item.",
                "  \\begin{itemize}",
                "  \\item Nested item.",
                "  \\end{itemize}",
                "\\item The item.",
            ],
            3,
        ),
    )
    for lines, text in cases:
        last = len(lines)
        expected = own_mark(monkeypatch, lines, last, last, {last: item})
        rows = {1: [(1, 56.0, 280.0, 480.0, 9.0)], text: above, last: above + item}
        viewing(monkeypatch, rows)
        assert for_range(lines, last, last) == expected, lines


def test_an_item_keeps_its_own_lines_when_the_line_above_answers_them(monkeypatch):
    """Should the line read as the text above answer the item's own printed lines - a list's \\begin line answers its
    first item's under enumitem's topsep=0pt (measured), so a line of list settings written beside it may too - or
    print below the item, in the column before it, the item keeps everything the tool gave it: what it shares with the
    line above is left out only when all of it prints above every line that is the item's alone, and one such line
    is left."""
    settings = ["The paragraph above.", "\\begin{itemize}\\setlength{\\itemsep}{0pt}", "\\item The item."]
    columns = ["The paragraph above, ending low in the first column.", "\\begin{itemize}", "\\item The item."]
    low = (1, 56.0, 700.0, 230.0, 9.0)
    item = (1, 310.0, 80.0, 230.0, 9.0)
    for lines, rows in (
        (settings, {2: PARAGRAPH + FIRST_ITEM, 3: PARAGRAPH + FIRST_ITEM}),
        (columns, {1: [low], 3: [low, item]}),
    ):
        expected = own_mark(monkeypatch, lines, 3, 3, {3: rows[3]})
        viewing(monkeypatch, rows)
        assert for_range(lines, 3, 3) == expected, lines


def test_the_text_above_an_item_is_found_in_the_lines_the_build_read(monkeypatch):
    """A line written above the list since the build moves today's numbers one down. The item's mark is still its own,
    because the text above it is found among the lines that build read, where the tool's numbers stand."""
    now = ["A line written since the build.", *ITEMS]
    expected = own_mark(monkeypatch, ITEMS, 3, 3, {3: FIRST_ITEM})
    viewing(monkeypatch, ITEM_ROWS)
    assert source.boxes_for_range(Path("main.pdf"), "main.tex", ITEMS, now, 4, 4, A4, BOX_LIMIT) == expected


def test_an_items_later_lines_keep_what_they_answer(monkeypatch):
    """Only what the \\item line itself answers is weighed against the text above. Here a line of list settings above
    the item answers the item's first printed line, as the \\item line does, and the item's second source line answers
    that printed line too, with the item's second: both printed lines are the range's, and the mark keeps them."""
    lines = [
        "The paragraph above.",
        "\\begin{itemize}\\setlength{\\itemsep}{0pt}",
        "\\item The item starts on this line",
        "and goes on to a second printed line.",
    ]
    first, second = FIRST_ITEM[0], SECOND_ITEM[0]
    rows = {2: [first], 3: [first], 4: [first, second]}
    expected = own_mark(monkeypatch, lines, 3, 4, {3: [first], 4: [first, second]})
    viewing(monkeypatch, rows)
    assert for_range(lines, 3, 4) == expected


def test_an_item_whose_text_starts_below_its_item_line_leaves_out_the_text_above(monkeypatch):
    """A bare \\item line with the item's words on the line below answers only the last printed line of the item
    before it. What the range's later lines answer is the item's own, so that line still prints above all of the
    item's, and the mark is the item's own line alone."""
    lines = ["\\begin{itemize}", "\\item The item above.", "\\item", "The item's words on the line below."]
    rows = {2: FIRST_ITEM, 3: FIRST_ITEM, 4: SECOND_ITEM}
    expected = own_mark(monkeypatch, lines, 3, 4, {4: SECOND_ITEM})
    viewing(monkeypatch, rows)
    assert for_range(lines, 3, 4) == expected


@pytest.mark.parametrize("line", (2, 3))
def test_a_sizeless_box_of_the_item_is_no_evidence_for_it(monkeypatch, line):
    """A line of the item - its \\item line or the line after it - answers a box of no height in the page's top margin
    as well as its own (SyncTeX answers some lines with such boxes; mark_boxes.line_boxes). The mark never draws it, so it
    does not count as the range's own: the item above, which the \\item line answers too, still prints before every box
    the mark draws, and is left out."""
    lines = ["\\item The item above.", "\\item The item starts on this line", "and goes on to a second printed line."]
    margin = (1, 56.0, 40.0, 35.4, 0.0)
    third = (1, 58.51, 374.0, 482.0, 9.87)
    own = {2: SECOND_ITEM, 3: [third]}
    own[line] = [margin, *own[line]]
    expected = own_mark(monkeypatch, lines, 2, 3, own)
    rows = {**own, 1: FIRST_ITEM, 2: FIRST_ITEM + own[2]}
    viewing(monkeypatch, rows)
    assert for_range(lines, 2, 3) == expected


def synctex_edit_tool(monkeypatch, line_at):
    """Stand in for the `synctex edit` tool: answers main.tex at line_at(x, y) for the point it is asked; returns the
    list of the points the tool was started for, in points, in order."""
    started = []

    def run(command, **kwargs):
        """One start of the tool: record the point of its -o argument and print SyncTeX's answer for it."""
        page, x, y, _ = command[3].split(":", 3)
        started.append((int(page), float(x), float(y)))
        return SimpleNamespace(
            stdout="SyncTeX result begin\nInput:main.tex\nLine:%d\nSyncTeX result end\n" % line_at(x, y)
        )

    monkeypatch.setattr(source.subprocess, "run", run)
    return started


def test_a_point_starts_synctex_once_and_answers_its_line(monkeypatch):
    """A box with no width and no height - a point, as GET /api/pair-place asks - samples one place: the tool is
    started once, not once per sample, and the answer is that place's line (#612)."""
    started = synctex_edit_tool(monkeypatch, lambda x, y: 7)
    assert source.by_synctex(Path("x.pdf"), 2, 100.0, 200.0, 100.0, 200.0) == ("main.tex", 7, 7)
    assert started == [(2, 100.0, 200.0)]


def test_many_answers_at_once_share_one_bound_on_synctex_processes(monkeypatch):
    """Twelve drags answered at the same time run no more than SYNCTEX_PROCESSES of SyncTeX at once in all, a mark's
    lines among them, and each gets the answer it gets alone. One drag alone still runs SYNCTEX_WORKERS side by side."""
    lock = threading.Lock()
    running = most = 0
    wanted, together = source.SYNCTEX_WORKERS, threading.Event()

    def run(command, **kwargs):
        """One start of the tool: it goes on until as many run as are wanted together, and a moment more."""
        nonlocal running, most
        with lock:
            running += 1
            most = max(most, running)
            if running >= wanted:
                together.set()
        together.wait(5)
        time.sleep(0.002)
        with lock:
            running -= 1
        return SimpleNamespace(stdout="Input:main.tex\nLine:7\n")

    monkeypatch.setattr(source.subprocess, "run", run)
    box = (100.0, 100.0, 400.0, 300.0)
    alone = source.by_synctex(Path("x.pdf"), 1, *box)
    assert (alone, most) == (("main.tex", 7, 7), source.SYNCTEX_WORKERS)
    wanted, together = source.SYNCTEX_PROCESSES, threading.Event()

    def ask(k):
        """The k-th answer: a drag, or every third one the boxes of a line of a mark."""
        if k % 3 == 2:
            return [source.synctex_view(Path("x.pdf"), "main.tex", line) for line in range(1, 9)]
        return source.by_synctex(Path("x.pdf"), 1, *box)

    with ThreadPoolExecutor(max_workers=12) as pool:
        answers = list(pool.map(ask, range(12)))
    assert [a for k, a in enumerate(answers) if k % 3 != 2] == [alone] * 8
    assert most == source.SYNCTEX_PROCESSES > source.SYNCTEX_WORKERS


def test_a_box_of_no_width_starts_synctex_once_per_row(monkeypatch):
    """A box of no width samples its columns at one x: each of its three rows is asked once, and the answer spans the
    rows' lines (one per row, the line number being the row's height) as it does when every sample is asked."""
    started = synctex_edit_tool(monkeypatch, lambda x, y: int(float(y)))
    assert source.by_synctex(Path("x.pdf"), 1, 50.0, 10.0, 50.0, 30.0) == ("main.tex", 13, 26)
    assert sorted(started) == [(1, 50.0, 13.33), (1, 50.0, 20.0), (1, 50.0, 26.67)]


def test_a_box_with_room_starts_synctex_at_every_sample(monkeypatch):
    """A drag with width and height samples distinct places, and each is asked: the smallest grid, four places."""
    started = synctex_edit_tool(monkeypatch, lambda x, y: 3)
    assert source.by_synctex(Path("x.pdf"), 1, 0.0, 0.0, 10.0, 10.0) == ("main.tex", 3, 3)
    assert sorted(started) == [(1, 2.5, 2.5), (1, 2.5, 7.5), (1, 7.5, 2.5), (1, 7.5, 7.5)]


def meet(tool):
    """tool as one that answers only once a second call of it runs at the same time; a call left alone for five seconds
    raises threading.BrokenBarrierError."""
    both = threading.Barrier(2, timeout=5)

    def met(*args):
        """Wait for the second call, then answer as tool does."""
        both.wait()
        return tool(*args)

    return met


def test_the_places_of_a_box_are_asked_at_the_same_time(monkeypatch):
    """SyncTeX reads the whole build's record at every start, a fifth of a second for a book, so a box's places do not
    wait for each other; the answers keep the order of the places."""
    monkeypatch.setattr(source, "synctex_edit", meet(lambda pdf, page, x, y: ("main.tex", int(x * 2 + y))))
    answers = {}
    assert source.by_synctex(Path("x.pdf"), 1, 0.0, 0.0, 10.0, 10.0, answers=answers) == ("main.tex", 7, 22)
    assert list(answers) == [(2.5, 2.5), (2.5, 7.5), (7.5, 2.5), (7.5, 7.5)]
    assert [line for _file, line in answers.values()] == [7, 12, 17, 22]


def test_the_lines_of_a_range_are_asked_at_the_same_time(monkeypatch):
    """The lines of a mark do not wait for each other either, and their boxes are the ones read one after another."""
    rows = {line: [(1, 56.69, 100.0 + 16.0 * line, 481.89, 11.5)] for line in range(1, 5)}
    lines = ["Line %d." % line for line in rows]
    monkeypatch.setattr(source, "synctex_view", lambda pdf, tex, line: rows[line])
    alone = for_range(lines, 1, 4)
    monkeypatch.setattr(source, "synctex_view", meet(source.synctex_view))
    assert len(alone) == 1
    assert for_range(lines, 1, 4) == alone


def test_a_caller_is_given_what_synctex_answered_at_each_place(monkeypatch):
    """answers holds the file and line SyncTeX named at each place asked, or None where it named none: here at the lower
    of a box's two rows, so the range is the upper row's."""
    synctex_edit_tool(monkeypatch, lambda x, y: 0 if float(y) > 5 else int(float(x)))
    answers = {}
    assert source.by_synctex(Path("x.pdf"), 1, 0.0, 0.0, 30.0, 10.0, answers=answers) == ("main.tex", 7, 22)
    assert answers == {
        (7.5, 2.5): ("main.tex", 7),
        (22.5, 2.5): ("main.tex", 22),
        (7.5, 7.5): None,
        (22.5, 7.5): None,
    }


def test_the_lines_named_are_those_of_the_points_between_a_boxs_words(monkeypatch):
    """named_lines gives the lines SyncTeX named at the points on or between words level with them: not at one above
    the words, beside them or level with a word of another line only, nor in another file, nor the line of the page's
    corner. A box that holds no word has no such point, and SyncTeX is not asked for the corner."""
    started = synctex_edit_tool(monkeypatch, lambda x, y: 40)
    words = [source.PageWord(*box, "x") for box in ((10, 10, 20, 20), (50, 12, 60, 22), (0, 30, 5, 40))]
    told = {(15.0, 15.0): 7, (35.0, 15.0): 10, (55.0, 21.0): 8, (2.0, 35.0): 9}
    white = {(15.0, 5.0): 1, (15.0, 25.0): 2, (5.0, 15.0): 3, (65.0, 15.0): 4, (35.0, 21.0): 5, (35.0, 35.0): 6}
    answers = {at: ("main.tex", line) for at, line in (told | white).items()}
    answers |= {(12.0, 15.0): ("other.tex", 11), (13.0, 15.0): ("main.tex", 40), (14.0, 15.0): None}
    assert source.named_lines(Path("x.pdf"), 1, answers, "main.tex", {}, words) == {7, 8, 9, 10}
    assert started == [(1, 0.0, 0.0)]
    assert source.named_lines(Path("x.pdf"), 1, answers, "main.tex", {}, []) == set()
    assert len(started) == 1


def test_the_highest_and_the_lowest_word_of_a_box_are_asked_when_no_point_is_level_with_them(monkeypatch):
    """The points of a wide box miss a short line at its top or bottom edge, so named_lines asks SyncTeX at the middle
    of the word there; not at a word that a point is level with, nor at one between the two."""
    started = synctex_edit_tool(monkeypatch, lambda x, y: int(float(y)) or 40)
    words = [source.PageWord(100.0, top, 110.0, top + 10.0, "x") for top in (20.0, 0.0, 60.0, 40.0)]

    def asked(*points):
        """The lines of the box's words when its points at these heights were named line 99, and where else SyncTeX was
        asked."""
        started.clear()
        answers = {(105.0, y): ("main.tex", 99) for y in points}
        lines = source.named_lines(Path("x.pdf"), 1, answers, "main.tex", {}, words)
        return lines, [(x, y) for _, x, y in started if (x, y) != (0.0, 0.0)]

    assert asked(25.0) == ({5, 65, 99}, [(105.0, 5.0), (105.0, 65.0)])
    assert asked(5.0, 45.0) == ({65, 99}, [(105.0, 65.0)])
    assert asked(5.0, 65.0) == ({99}, [])
    assert asked() == ({5, 65}, [(105.0, 5.0), (105.0, 65.0)])


def test_a_box_whose_first_or_last_word_is_named_as_a_blank_place_is_on_no_line_known(monkeypatch):
    """LuaTeX has SyncTeX name some words by the line of the page's blank places. When the box's highest or lowest word is
    one of them, at the points level with it and at its middle, named_lines gives no line, not those of the other words;
    a word between the two may be one."""
    words = [source.PageWord(100.0, top, 110.0, top + 10.0, "x") for top in (0.0, 20.0, 40.0)]
    answers: source.PointAnswers = {(105.0, top + 5.0): ("main.tex", 7) for top in (0.0, 20.0, 40.0)}
    for unknown, lines in ((0.0, set()), (20.0, {7}), (40.0, set())):
        synctex_edit_tool(monkeypatch, lambda x, y: 40)
        named = answers | {(105.0, unknown + 5.0): ("main.tex", 40)}
        assert source.named_lines(Path("x.pdf"), 1, named, "main.tex", {}, words) == lines, unknown


def test_the_first_and_the_last_word_from_the_left_are_asked_when_no_point_is_as_far_out(monkeypatch):
    """The points of a wide box miss a narrow table beside another, so named_lines asks SyncTeX at the middle of the
    box's leftmost and rightmost word when every point that told is further in; not when one is as far out. A line that
    sets nothing, as SyncTeX names the side of a display by, tells nothing there, nor does a blank place."""
    started = synctex_edit_tool(monkeypatch, lambda x, y: int(float(x)) // 100 or 40)
    words = [source.PageWord(left, 10.0, left + 10.0, 20.0, "x") for left in (500.0, 300.0, 100.0, 700.0)]
    lines = {1: "$a$ & $b$ \\\\", 3: "\\end{tabular}", 7: "\\end{tabular}"}

    def asked(lines, *points):
        """The lines of the box's words when its points this far from the left were named line 3, and where else SyncTeX
        was asked, from the left: the two are asked at once, in either order."""
        started.clear()
        answers = {(x, 15.0): ("main.tex", 3) for x in points}
        named = source.named_lines(Path("x.pdf"), 1, answers, "main.tex", lines, words)
        return named, sorted(x for _, x, y in started if y != 0.0)

    assert asked(lines, 305.0, 505.0) == ({1, 3, 7}, [105.0, 705.0])
    assert asked(lines, 105.0) == ({3, 7}, [705.0])
    assert asked(lines, 110.0, 705.0) == ({3}, [])
    assert asked(lines | {1: "\\begin{tabular}{ll}", 7: "  % a comment"}, 305.0) == ({3}, [105.0, 705.0])
    words.append(source.PageWord(4010.0, 10.0, 4020.0, 20.0, "x"))
    assert asked(lines, 305.0) == ({1, 3}, [105.0, 4015.0])


def test_the_word_a_box_begins_on_and_the_one_it_ends_on_are_asked(monkeypatch):
    """The text of a box may begin or end with one word of another paragraph, which no point is on: named_lines asks
    SyncTeX at the first word of the highest row and at the last of the lowest, unless a point that told is on them. A
    line that sets nothing tells nothing there."""
    started = synctex_edit_tool(monkeypatch, lambda x, y: int(float(x)) + int(float(y)))
    rows = [(top, left) for top in (10.0, 30.0, 50.0) for left in (100.0, 200.0, 300.0, 400.0)]
    words = [source.PageWord(left, top, left + 20.0, top + 10.0, "x") for top, left in rows]
    row = {(x, y): ("main.tex", 7) for x in (215.0, 315.0) for y in (15.0, 35.0, 55.0)}
    row |= dict.fromkeys([(105.0, 35.0), (415.0, 35.0)], ("main.tex", 7))

    def asked(lines, points=()):
        """The lines of the box's words when its points told line 7, and where else SyncTeX was asked."""
        started.clear()
        answers = row | dict.fromkeys(points, ("main.tex", 7))
        named = source.named_lines(Path("x.pdf"), 1, answers, "main.tex", lines, words)
        return named, sorted((x, y) for _, x, y in started if (x, y) != (0.0, 0.0))

    lines = {125: "The start.", 465: "The end."}
    assert asked(lines) == ({7, 125, 465}, [(110.0, 15.0), (410.0, 55.0)])
    assert asked(lines, [(105.0, 15.0), (415.0, 55.0)]) == ({7}, [])
    assert asked(lines, [(105.0, 55.0), (415.0, 15.0)]) == ({7, 125, 465}, [(110.0, 15.0), (410.0, 55.0)])
    assert asked(lines | {125: ""}) == ({7, 465}, [(110.0, 15.0), (410.0, 55.0)])


def test_a_picture_tells_where_the_box_goes_on_into_it(monkeypatch):
    """A picture may print no word, and SyncTeX names its line for the white space around it as well. named_lines gives
    that line when points at two heights above the box's words, or below them, are named so: not for one of a height,
    for points level with the words, or for one above and one below; nor when the line is a comment, is in another file
    or is the one of the page's blank places. The numbers on a plot's axes are words of the picture."""
    words = [source.PageWord(100.0, 50.0, 110.0, 60.0, "x")]
    lines = {5: "\\includegraphics{photo.png}", 9: "\\end{equation}"}

    def named(heights, name="main.tex", corner=40, lines=lines, words=words):
        """The lines named for the word on line 9 and for points right of it at some heights on line 5 of a file."""
        synctex_edit_tool(monkeypatch, lambda x, y: corner)
        answers: source.PointAnswers = {(300.0, y): (name, 5) for y in heights}
        answers |= {(301.0, y): (name, 5) for y in heights} | {(105.0, 55.0): ("main.tex", 9)}
        return source.named_lines(Path("x.pdf"), 1, answers, "main.tex", lines, words)

    for heights in ((20.0, 30.0), (30.0, 40.0, 55.0, 70.0), (70.0, 80.0)):
        assert named(heights) == {5, 9}, heights
    for heights in ((40.0,), (52.0, 55.0, 58.0), (45.0, 65.0)):
        assert named(heights) == {9}, heights
    ticks = [source.PageWord(250.0, y, 260.0, y + 8.0, "100") for y in (10.0, 40.0)]
    assert named((20.0, 30.0), words=[*words, *ticks]) == {5, 9}
    assert named((20.0, 30.0), name="other.tex") == {9}
    assert named((20.0, 30.0), corner=5) == {9}
    assert named((20.0, 30.0), lines=lines | {5: "% \\includegraphics{photo.png}"}) == {9}


def test_a_page_number_a_box_holds_says_nothing(monkeypatch):
    """The page's number is named as its blank places are. A box that holds it below an equation at the foot of the page
    is still on the lines of the words above it; a box that holds numbers only is on theirs."""
    synctex_edit_tool(monkeypatch, lambda x, y: 40 if float(y) in (0.0, 65.0) else 7)
    words = [
        source.PageWord(100.0, top, 110.0, top + 10.0, text) for top, text in ((0.0, "x"), (20.0, "y"), (60.0, "12"))
    ]
    assert source.named_lines(Path("x.pdf"), 1, {(105.0, 65.0): ("main.tex", 40)}, "main.tex", {}, words) == {7}
    assert source.named_lines(Path("x.pdf"), 1, {}, "main.tex", {}, [words[2]]) == set()
    assert source.named_lines(
        Path("x.pdf"), 1, {}, "main.tex", {}, [source.PageWord(100.0, 20.0, 110.0, 30.0, "3")]
    ) == {7}


@pytest.mark.parametrize("angle", [90, 180, 270])
def test_the_words_a_box_holds_on_a_turned_page_are_level(angle):
    """On a page shown turned, two words of one line are not level; a box around them holds both, put back where SyncTeX
    has them, and not the word of the next line that it cuts at the edge."""
    frame = PageFrame(400.0, 600.0, angle)
    line = [source.PageWord(50.0, 100.0, 80.0, 110.0, "one"), source.PageWord(90.0, 100.0, 130.0, 110.0, "two")]
    below = source.PageWord(50.0, 112.0, 80.0, 122.0, "cut")

    def shown(left, top, right, bottom):
        """The box as the turned page shows it, by its corners."""
        x, y, width, height = frame.display((left, top, right - left, bottom - top))
        return x, y, x + width, y + height

    words = [source.PageWord(*shown(w.left, w.top, w.right, w.bottom), w.text) for w in (*line, below)]
    assert source.held_words(words, *shown(45.0, 95.0, 135.0, 116.0), TurnedPage(frame)) == line


def test_a_box_holds_the_words_whose_middle_height_is_in_it():
    """held_words takes a word the box covers from its middle up or down, and none it only touches at the top or the
    bottom, or that stands beside it."""
    words = [source.PageWord(0.0, top, 30.0, top + 10.0, str(top)) for top in (0.0, 14.0, 28.0, 42.0)]
    assert [w.text for w in source.held_words(words, 20.0, 6.0, 60.0, 34.0)] == ["14.0", "28.0"]
    assert [w.text for w in source.held_words(words, 20.0, 4.0, 60.0, 32.0)] == ["0.0", "14.0"]
    assert source.held_words(words, 31.0, 0.0, 60.0, 60.0) == []


def bbox_report(*words):
    """What `pdftotext -bbox` prints for a page holding words, each (xMin, yMin, xMax, yMax, text)."""
    rows = "".join(
        '    <word xMin="%f" yMin="%f" xMax="%f" yMax="%f">%s</word>\n' % (x0, y0, x1, y1, text)
        for x0, y0, x1, y1, text in words
    )
    return '<page width="595" height="842">\n%s</page>\n' % rows


def test_letters_set_down_a_column_are_one_word_up_to_a_stop():
    """Japanese set from the top of the page down: pdftotext gives each letter as a word whose box reaches over the next
    one's, and a stop in the form it has in such a text. A letter of the next column, and one of a row below in a table, is
    another word."""
    column = [(500, 100 + 10 * at, 510, 114 + 10 * at, letter) for at, letter in enumerate("壁の温度︑熱は")]
    words = source.printed_words(bbox_report(*column, (480, 100, 490, 114, "窓")))
    assert [(word.text, word.top, word.bottom) for word in words] == [
        ("壁の温度、", 100.0, 154.0),
        ("熱は", 150.0, 174.0),
        ("窓", 100.0, 114.0),
    ]
    cells = [(500, 100 + 16 * at, 510, 114 + 16 * at, letter) for at, letter in enumerate("壁窓")]
    assert [word.text for word in source.printed_words(bbox_report(*cells))] == ["壁", "窓"]


def test_the_quote_of_text_set_down_a_column_has_its_letters_side_by_side(monkeypatch, tmp_path):
    """pdftotext prints each letter of such a text on a line of its own."""
    monkeypatch.setattr(source, "cropped_text", lambda *_: "壁\nの\n\n温\n度\n︑\n12.5\n窓 heat\n")
    text = source.region_text(tmp_path / "x.pdf", 1, 0.0, 0.0, 9.0, 9.0, source.PageWordsCache())
    assert text == "壁の温度、\n12.5\n窓 heat"


def page_words_tool(monkeypatch, answers):
    """Stand in for `pdftotext -bbox`: each start takes the next of answers - a report printed with exit status 0,
    an exception to raise, or (status, report) - and records the page it was asked for; returns that list."""
    started = []
    queue = list(answers)

    def run(command, **kwargs):
        """One start of the tool for the page of its -f argument."""
        assert command[:2] == ["pdftotext", "-bbox"], command
        started.append(int(command[command.index("-f") + 1]))
        answer = queue.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        status, report = answer if isinstance(answer, tuple) else (0, answer)
        return SimpleNamespace(returncode=status, stdout=report)

    monkeypatch.setattr(source.subprocess, "run", run)
    return started


def built_pdf(tmp_path, content=b"%PDF-1.5 one"):
    """A file standing for a build's PDF: the cache keys a page by the file's identity, not by what it holds."""
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(content)
    return pdf


def test_a_page_of_one_pdf_is_read_once_for_every_point(monkeypatch, tmp_path):
    """GET /api/pair-place asks up to nine points of one page (#612): the page's words are read the first time and
    answered from the cache after, the same words, entities decoded."""
    pdf = built_pdf(tmp_path)
    started = page_words_tool(monkeypatch, [bbox_report((10, 20, 40, 30, "A&amp;B"))])
    cache = source.PageWordsCache()
    first = cache.read(pdf, 3, None)
    assert first == (source.PageWord(10.0, 20.0, 40.0, 30.0, "A&B"),)
    assert cache.read(pdf, 3, None) == first
    assert started == [3]


def test_each_page_is_read_for_itself(monkeypatch, tmp_path):
    """Another page of the same PDF is another read; the first page is still answered from the cache."""
    pdf = built_pdf(tmp_path)
    started = page_words_tool(monkeypatch, [bbox_report((1, 1, 2, 2, "two")), bbox_report((1, 1, 2, 2, "three"))])
    cache = source.PageWordsCache()
    assert [w.text for w in cache.read(pdf, 2, None)] == ["two"]
    assert [w.text for w in cache.read(pdf, 3, None)] == ["three"]
    assert [w.text for w in cache.read(pdf, 2, None)] == ["two"]
    assert started == [2, 3]


def replaced_atomically(pdf):
    """A rebuild's way: another file of the same size and modification time renamed over pdf (another inode)."""
    before = pdf.stat()
    fresh = pdf.with_name("fresh.pdf")
    fresh.write_bytes(b"x" * before.st_size)
    os.utime(fresh, ns=(before.st_atime_ns, before.st_mtime_ns))
    os.replace(fresh, pdf)


def rewritten_in_place(pdf):
    """A legacy build's way: the same file rewritten to the same size, its modification time a second later."""
    before = pdf.stat()
    pdf.write_bytes(b"y" * before.st_size)
    os.utime(pdf, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))


def rewritten_longer(pdf):
    """The same file rewritten with more bytes."""
    pdf.write_bytes(b"%PDF-1.5 rebuilt with more pages")


@pytest.mark.parametrize("replace", [replaced_atomically, rewritten_in_place, rewritten_longer])
def test_a_replaced_pdf_is_read_again(monkeypatch, tmp_path, replace):
    """A rebuild publishes another file, and a legacy build rewrites the same path: either is a new version, read
    again - a new inode alone, a new modification time alone or a new size alone tells it - not answered with the
    words of the page that was replaced."""
    pdf = built_pdf(tmp_path)
    started = page_words_tool(monkeypatch, [bbox_report((1, 1, 2, 2, "old")), bbox_report((1, 1, 2, 2, "new"))])
    cache = source.PageWordsCache()
    assert [w.text for w in cache.read(pdf, 1, None)] == ["old"]
    replace(pdf)
    assert [w.text for w in cache.read(pdf, 1, None)] == ["new"]
    assert started == [1, 1]


@pytest.mark.parametrize(
    "failure", [subprocess.TimeoutExpired("pdftotext", 15), FileNotFoundError("pdftotext")], ids=["timeout", "missing"]
)
def test_a_read_that_does_not_finish_answers_no_words_and_is_not_kept(monkeypatch, tmp_path, failure):
    """A timeout or a missing tool answers no words, and the next point reads the page again."""
    pdf = built_pdf(tmp_path)
    started = page_words_tool(monkeypatch, [failure, bbox_report((1, 1, 2, 2, "word"))])
    cache = source.PageWordsCache()
    assert cache.read(pdf, 1, None) == ()
    assert [w.text for w in cache.read(pdf, 1, None)] == ["word"]
    assert started == [1, 1]


def test_a_read_that_exits_with_a_failure_answers_what_it_printed_and_is_not_kept(monkeypatch, tmp_path):
    """A failing exit answers the words the tool printed, as the page's words were read before the cache, but they
    are not kept: the next point reads the page again."""
    pdf = built_pdf(tmp_path)
    started = page_words_tool(
        monkeypatch, [(1, bbox_report((1, 1, 2, 2, "partial"))), bbox_report((1, 1, 2, 2, "whole"))]
    )
    cache = source.PageWordsCache()
    assert [w.text for w in cache.read(pdf, 1, None)] == ["partial"]
    assert [w.text for w in cache.read(pdf, 1, None)] == ["whole"]
    assert started == [1, 1]


def test_a_pdf_that_cannot_be_identified_is_read_every_time(monkeypatch, tmp_path):
    """A PDF that cannot be stat'ed has no version to key its words by: each point reads the page."""
    started = page_words_tool(monkeypatch, [bbox_report((1, 1, 2, 2, "w"))] * 2)
    cache = source.PageWordsCache()
    for _ in range(2):
        assert [w.text for w in cache.read(tmp_path / "gone.pdf", 1, None)] == ["w"]
    assert started == [1, 1]


def test_the_cache_keeps_the_last_sixteen_pages(monkeypatch, tmp_path):
    """A process keeps sixteen pages' words: the seventeenth page read drops the first, which is read again."""
    pdf = built_pdf(tmp_path)
    started = page_words_tool(monkeypatch, [bbox_report((1, 1, 2, 2, "p%d" % n)) for n in range(1, 19)])
    cache = source.PageWordsCache()
    for page in range(1, 18):
        cache.read(pdf, page, None)
    cache.read(pdf, 17, None)
    cache.read(pdf, 1, None)
    assert started == [*range(1, 18), 1]


# ---------------------------------------------------------------- Pages that left before the range was read

FOUR_LINES = ["Text before.", "First of the range.", "Second of the range.", "Text after."]
PAGE_NUMBER = (1, 300.0, 690.0, 20.0, 10.0)


def left_at(folder, line, body=""):
    """A PDF path in `folder` whose SyncTeX file says page 1 left as TeX read `line` of main.tex; `body` stands in the
    page's body beside a printed line of line 1. Nothing but the SyncTeX file is written."""
    records = (
        "SyncTeX Version:1\nInput:1:/copy/./main.tex\nContent:\n{1\n[1,%d:0,0:9,9,0\n[1,%d:1,1:8,7,0\n"
        "(1,1:1,2:8,1,0\n)\n%s]\n(1,%d:1,8:8,1,0\n)\n]\n}1\n" % (line, line, body, line)
    )
    (folder / "main.synctex.gz").write_bytes(gzip.compress(records.encode()))
    return folder / "main.pdf"


def pages_of(pdf, lo, hi, tex="/copy/main.tex", names=()):
    """The pages the mark of lines lo..hi of FOUR_LINES has pieces on."""
    pieces = source.boxes_for_range(pdf, tex, None, FOUR_LINES, lo, hi, A4, BOX_LIMIT, names=names)
    return [page for page, _ in pieces]


def test_a_page_that_left_before_a_line_was_read_is_no_place_of_that_line(monkeypatch, tmp_path):
    """The first line of a paragraph is the line TeX reads as the page before leaves, and SyncTeX answers it with that
    page's foot: the mark keeps to the page the paragraph prints on, also when the build knows the file by another
    spelling. Without a SyncTeX file there is nothing to tell by, and the answer stands as the tool gives it."""
    viewing(monkeypatch, {2: [PAGE_NUMBER, (2, 56.69, 100.0, 481.89, 11.5)], 3: [(2, 56.69, 116.0, 481.89, 11.5)]})
    assert pages_of(left_at(tmp_path, 2), 2, 3) == [2]
    assert pages_of(tmp_path / "main.pdf", 2, 3, tex="/elsewhere/main.tex", names=("/copy//main.tex",)) == [2]
    assert pages_of(tmp_path / "other.pdf", 2, 3) == [1, 2]


def test_a_line_keeps_the_pages_that_may_hold_its_text(monkeypatch, tmp_path):
    """A page that left later in the file, one that left in another file, and one that holds a box made at the very line
    it left at: the line may print there, so nothing is taken from its answer."""
    viewing(monkeypatch, {2: [PAGE_NUMBER, (2, 56.69, 100.0, 481.89, 11.5)], 3: [(2, 56.69, 116.0, 481.89, 11.5)]})
    printed = "(1,2:1,3:8,1,0\n)\n(1,3:1,4:8,1,0\n)\n"  # the record of the lines that the tool has boxes of
    assert pages_of(left_at(tmp_path, 4, body=printed), 2, 3) == [1, 2]
    assert pages_of(left_at(tmp_path, 1), 2, 3, tex="/copy/part.tex") == [1, 2]
    assert pages_of(left_at(tmp_path, 2, body="(1,2:1,3:8,1,0\n)\n"), 2, 3) == [1, 2]


def test_a_line_answered_with_the_next_lines_boxes_stands_where_that_line_does(monkeypatch, tmp_path):
    """A line with no box, an \\appendix over its first \\section, is answered with the next line's: when the page left
    at that next line, its foot is not the first line's either."""
    rows = [PAGE_NUMBER, (2, 56.69, 100.0, 481.89, 11.5)]
    viewing(monkeypatch, {2: rows, 3: rows})
    assert pages_of(left_at(tmp_path, 3), 2, 3) == [2]
