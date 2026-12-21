"""The forward SyncTeX call reads the tool's records faithfully and answers nothing when the tool fails, the name it
selects a file by holds through a symlinked checkout, a page of no size is answered with no boxes, and a range that
opens and closes one environment is answered without asking its own \\begin and \\end lines."""

import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from limn.pins.location import source
from limn.pins.location.mapping import BOX_LIMIT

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
# line opens it and its last line closes it (mapping.rung_ladder).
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
    """Stub the forward pass with `rows` (line -> boxes) and answer the list the lines are recorded in."""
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
    assert calls == [2, 3, 4]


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
    assert calls == [2, 3, 4]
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
        assert calls == [1, 2, 3]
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
    an \\end line carrying a last row, has boxes of its own: it is asked, and only a bare delimiter is dropped."""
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
    )
    for lines, asked in cases:
        calls = viewing(monkeypatch, rows)
        for_range(lines, 1, 3)
        assert calls == asked, lines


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
    as well as its own (SyncTeX answers some lines with such boxes; mapping.line_boxes). The mark never draws it, so it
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


def test_a_box_of_no_width_starts_synctex_once_per_row(monkeypatch):
    """A box of no width samples its columns at one x: each of its three rows is asked once, and the answer spans the
    rows' lines (one per row, the line number being the row's height) as it does when every sample is asked."""
    started = synctex_edit_tool(monkeypatch, lambda x, y: int(float(y)))
    assert source.by_synctex(Path("x.pdf"), 1, 50.0, 10.0, 50.0, 30.0) == ("main.tex", 13, 26)
    assert started == [(1, 50.0, 13.33), (1, 50.0, 20.0), (1, 50.0, 26.67)]


def test_a_box_with_room_starts_synctex_at_every_sample(monkeypatch):
    """A drag with width and height samples distinct places, and each is asked: the smallest grid, four places."""
    started = synctex_edit_tool(monkeypatch, lambda x, y: 3)
    assert source.by_synctex(Path("x.pdf"), 1, 0.0, 0.0, 10.0, 10.0) == ("main.tex", 3, 3)
    assert sorted(started) == [(1, 2.5, 2.5), (1, 2.5, 7.5), (1, 7.5, 2.5), (1, 7.5, 7.5)]


def bbox_report(*words):
    """What `pdftotext -bbox` prints for a page holding words, each (xMin, yMin, xMax, yMax, text)."""
    rows = "".join(
        '    <word xMin="%f" yMin="%f" xMax="%f" yMax="%f">%s</word>\n' % (x0, y0, x1, y1, text)
        for x0, y0, x1, y1, text in words
    )
    return '<page width="595" height="842">\n%s</page>\n' % rows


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
    first = cache.read(pdf, 3)
    assert first == (source.PageWord(10.0, 20.0, 40.0, 30.0, "A&B"),)
    assert cache.read(pdf, 3) == first
    assert started == [3]


def test_each_page_is_read_for_itself(monkeypatch, tmp_path):
    """Another page of the same PDF is another read; the first page is still answered from the cache."""
    pdf = built_pdf(tmp_path)
    started = page_words_tool(monkeypatch, [bbox_report((1, 1, 2, 2, "two")), bbox_report((1, 1, 2, 2, "three"))])
    cache = source.PageWordsCache()
    assert [w.text for w in cache.read(pdf, 2)] == ["two"]
    assert [w.text for w in cache.read(pdf, 3)] == ["three"]
    assert [w.text for w in cache.read(pdf, 2)] == ["two"]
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
    assert [w.text for w in cache.read(pdf, 1)] == ["old"]
    replace(pdf)
    assert [w.text for w in cache.read(pdf, 1)] == ["new"]
    assert started == [1, 1]


@pytest.mark.parametrize(
    "failure", [subprocess.TimeoutExpired("pdftotext", 15), FileNotFoundError("pdftotext")], ids=["timeout", "missing"]
)
def test_a_read_that_does_not_finish_answers_no_words_and_is_not_kept(monkeypatch, tmp_path, failure):
    """A timeout or a missing tool answers no words, and the next point reads the page again."""
    pdf = built_pdf(tmp_path)
    started = page_words_tool(monkeypatch, [failure, bbox_report((1, 1, 2, 2, "word"))])
    cache = source.PageWordsCache()
    assert cache.read(pdf, 1) == ()
    assert [w.text for w in cache.read(pdf, 1)] == ["word"]
    assert started == [1, 1]


def test_a_read_that_exits_with_a_failure_answers_what_it_printed_and_is_not_kept(monkeypatch, tmp_path):
    """A failing exit answers the words the tool printed, as the page's words were read before the cache, but they
    are not kept: the next point reads the page again."""
    pdf = built_pdf(tmp_path)
    started = page_words_tool(
        monkeypatch, [(1, bbox_report((1, 1, 2, 2, "partial"))), bbox_report((1, 1, 2, 2, "whole"))]
    )
    cache = source.PageWordsCache()
    assert [w.text for w in cache.read(pdf, 1)] == ["partial"]
    assert [w.text for w in cache.read(pdf, 1)] == ["whole"]
    assert started == [1, 1]


def test_a_pdf_that_cannot_be_identified_is_read_every_time(monkeypatch, tmp_path):
    """A PDF that cannot be stat'ed has no version to key its words by: each point reads the page."""
    started = page_words_tool(monkeypatch, [bbox_report((1, 1, 2, 2, "w"))] * 2)
    cache = source.PageWordsCache()
    for _ in range(2):
        assert [w.text for w in cache.read(tmp_path / "gone.pdf", 1)] == ["w"]
    assert started == [1, 1]


def test_the_cache_keeps_the_last_sixteen_pages(monkeypatch, tmp_path):
    """A process keeps sixteen pages' words: the seventeenth page read drops the first, which is read again."""
    pdf = built_pdf(tmp_path)
    started = page_words_tool(monkeypatch, [bbox_report((1, 1, 2, 2, "p%d" % n)) for n in range(1, 19)])
    cache = source.PageWordsCache()
    for page in range(1, 18):
        cache.read(pdf, page)
    cache.read(pdf, 17)
    cache.read(pdf, 1)
    assert started == [*range(1, 18), 1]
