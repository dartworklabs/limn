"""The pure box math behind a pin's mark: the PDF boxes SyncTeX gives for a range's lines, filtered, padded, merged
(mark_boxes.line_boxes, range_pad, merge_boxes), and a range of today's file read back in the file a build read
(mark_boxes.built_range, and built_ranges for many ranges of one file), and whether a stored range is still its pin's
text at all (line_anchors.anchor_stands) - the gate a stored pin's mark passes before any box is asked for.

Run: uv run pytest -q src/limn/pins/location/tests/test_mapping.py
"""

import time
from dataclasses import replace

from limn.pins.location.drag_edges import said_once, whole_blocks
from limn.pins.location.line_anchors import anchor_stands
from limn.pins.location.mark_boxes import (
    BOX_LIMIT,
    built_range,
    built_ranges,
    line_boxes,
    merge_boxes,
    page_pad,
    range_pad,
)
from limn.pins.location.range_choice import known_range, trace_range
from limn.pins.location.tex_blocks import end_document_at, expand_block, rung_ladder
from limn.pins.location.tex_lines import strip_comment
from limn.pins.location.tex_macros import NO_CALLS

PAGE_W, PAGE_H = 595.28, 841.89


def test_line_boxes_drops_page_body_boxes():
    # a page body box (full text width, most of the page height) and two text lines
    rows = [(1, 72.0, 100.0, 467.0, 548.0), (1, 72.0, 231.0, 228.6, 8.86), (1, 72.0, 243.0, 228.6, 8.86)]
    assert line_boxes(rows, 841.89) == rows[1:]


def test_line_boxes_lets_height_alone_decide():
    wide_short = (1, 72.0, 100.0, 467.0, 20.0)  # a full-width table row stays
    narrow_tall = (1, 72.0, 100.0, 50.0, 548.0)  # a narrow but page-high box goes
    assert line_boxes([wide_short, narrow_tall], PAGE_H) == [wide_short]


def test_line_boxes_drops_a_column_body_box_and_keeps_a_line_of_it():
    # measured with synctex view on a two-column A4 article: the column body is only 38% of the page width
    column_body = (1, 310.605225, 124.802002, 228.642578, 547.945190)
    body_line = (1, 71.999985, 414.725774, 228.642578, 8.855677)
    assert line_boxes([column_body, body_line], 841.89) == [body_line]


def test_line_boxes_keeps_a_float_graphic_and_still_drops_a_page_body_box():
    """The share the filter cuts at lies between the two sizes measured on a real manuscript: the tallest float box
    there is a 221.669 pt graphic, 26.3% of an A4 page, and the page body box the filter exists for is 65%. At the
    quarter-page share this filter used to cut at, that graphic was dropped and its pin's mark covered the caption
    alone - 11% of the float."""
    graphic = (1, 56.69, 56.69, 481.89, 221.669)  # 26.33% of PAGE_H
    page_body = (1, 72.0, 100.0, 467.0, 547.23)  # 65.0% of PAGE_H
    assert line_boxes([graphic, page_body], PAGE_H) == [graphic]


def test_line_boxes_drops_a_box_with_no_height():
    """SyncTeX answers some lines with boxes of no size at all, and a mark drawn from one is a stray sliver.

    Measured on a deployed manuscript (v0.4.62, insulation-aging, manuscript_1st_kr.tex line 240): of the 34 boxes
    the line answered, four had a zero width or height, one of them 35.4 pt wide and 0 pt high in the page's top
    margin. The height filter above only drops boxes that are too big, so those four became pieces of the mark - and
    the topmost of them became the *first* piece, which is where the number badge, the undo chip, [View] and the
    popover sit. A reader then saw the pin's badge floating in the margin while the block of text the pin holds
    carried none. Over a 40-line sample of that manuscript three lines answered such a box, and in all three it was
    the first piece. A box of no size is not ink of the range, so it is not a line of text either."""
    margin = (4, 36.612904, 18.5, 35.407501, 0.0)  # measured
    body_line = (4, 37.612904, 771.887512, 520.049805, 6.713501)  # measured, the same line's real text
    assert line_boxes([margin, body_line], PAGE_H) == [body_line]


def test_line_boxes_drops_a_box_with_no_width():
    """The same, for the other side: `synctex view` answered (72.0, 72.0, 0.0, 0.0) twice for that line."""
    void = (4, 72.0, 72.0, 0.0, 0.0)  # measured
    sliver = (1, 72.0, 100.0, 0.0, 8.86)  # a box with height but no width is no ink either
    body_line = (1, 72.0, 231.0, 228.6, 8.86)
    assert line_boxes([void, sliver, body_line], PAGE_H) == [body_line]


def test_a_sizeless_box_changes_neither_the_padding_nor_the_pieces():
    """The whole mark of the measured line, with and without the boxes of no size.

    They do not only add pieces: they join the sort `range_pad` reads its steps from, and there the zero heights
    pulled the mean box height below the measured leading, so the padding came out 0.00 and the real lines stopped
    meeting. With them gone the padding is the leading of that text and the page's text is one piece."""
    sizeless = [(4, 36.612904, 18.5, 35.407501, 0.0), (4, 72.0, 72.0, 0.0, 0.0)]
    text = [(4, 37.612904, 107.4, 251.058517, 9.424634), (4, 37.612904, 119.4, 251.058517, 9.424634)]
    rows = line_boxes(sizeless + text, PAGE_H)
    assert rows == text
    pad = range_pad(rows)
    assert pad == 1.29  # (12.0 step - 9.42 mean height) / 2
    pieces = merge_boxes(rows, pad, PAGE_W, PAGE_H, BOX_LIMIT)
    assert len(pieces) == 1
    # the two lines as one block: their own corner and span, grown by the padding on every side, to 2 decimals
    assert pieces[0] == (4, 36.32, 106.11, 253.64, 24.0)


def test_line_boxes_of_nothing_is_nothing():
    assert line_boxes([], PAGE_H) == []


def test_range_pad_halves_the_blank_between_lines():
    rows = [(1, 72.0, 231.0, 228.6, 8.86), (1, 72.0, 242.96, 228.6, 8.86)]
    assert range_pad(rows) == 1.55


def test_range_pad_falls_back_to_a_share_of_the_line_height():
    assert range_pad([(1, 72.0, 231.0, 228.6, 12.75)]) == 2.23


def test_range_pad_ignores_the_gap_between_columns():
    # the second column's first line sits far above the first column's last: not a blank between lines
    rows = [(1, 72.0, 665.8, 228.6, 8.86), (1, 310.6, 127.9, 228.6, 8.86), (1, 310.6, 139.86, 228.6, 8.86)]
    assert range_pad(rows) == 1.55


def test_range_pad_follows_loose_line_spacing():
    # line spacing 1.8: boxes 8.86 high, 12.66 pt of blank between lines
    rows = [(1, 72.0, 231.0, 228.6, 8.86), (1, 72.0, 252.52, 228.6, 8.86)]
    assert range_pad(rows) == 6.33


def test_range_pad_follows_large_text():
    rows = [(1, 72.0, 231.0, 228.6, 21.0), (1, 72.0, 253.0, 228.6, 21.0)]
    assert range_pad(rows) == 0.50


def test_page_pad_is_at_most_half_the_pages_blank_and_never_more_than_the_ranges():
    """Tight lines narrow a lone line's share; loose ones leave the range's own padding; an unknown page changes none."""
    assert page_pad(1.55, 1.31) == 0.65
    assert page_pad(1.55, 14.69) == 1.55
    assert page_pad(1.55, 0.0) == 0.0
    assert page_pad(1.55, None) == 1.55


def test_merge_boxes_joins_by_the_ranges_blank_and_grows_by_the_pages():
    """A loosely spaced passage on a tightly set page stays one block, and grows only as far as the page allows."""
    rows = [(1, 72.0, 100.0 + 21.52 * i, 228.6, 8.86) for i in range(3)]
    assert merge_boxes(rows, 6.33, PAGE_W, PAGE_H, 8, grow=0.5) == [(1, 71.5, 99.5, 229.6, 52.9)]


def test_merge_boxes_joins_a_loosely_spaced_paragraph_into_one_piece():
    rows = [(1, 72.0, 100.0 + 21.52 * i, 228.6, 8.86) for i in range(10)]
    assert len(merge_boxes(rows, 6.33, PAGE_W, PAGE_H, 8)) == 1


def test_merge_boxes_takes_a_box_that_is_answered_many_times_for_one():
    """`synctex view` answers a display's last line with the box of each of its rows once for each node in it: thousands of
    boxes for a page of formulas, which a join of every two of them turned into seconds."""
    rows = [(1, 72.0, 100.0 + 12.0 * i, 228.6, 8.86) for i in range(40)]
    began = time.process_time()
    merged = merge_boxes(rows * 150, 1.55, PAGE_W, PAGE_H, 8)
    assert time.process_time() - began < 1.0
    assert merged == merge_boxes(rows, 1.55, PAGE_W, PAGE_H, 8)


def test_merge_boxes_joins_one_column_and_keeps_two():
    # first column's last line, then the second column's block
    rows = [(1, 72.0, 665.8, 228.6, 8.86), (1, 310.6, 127.9, 228.6, 8.86), (1, 310.6, 139.8, 228.6, 8.86)]
    out = merge_boxes(rows, 0.0, 595.28, 841.89, 8)
    assert len(out) == 2


def test_merge_boxes_joins_stacked_lines_into_one_box():
    rows = [(1, 72.0, 231.0, 228.6, 8.86), (1, 72.0, 242.96, 200.0, 8.86)]
    assert merge_boxes(rows, 0.0, PAGE_W, PAGE_H, 8) == [(1, 72.0, 231.0, 228.6, 20.82)]


def test_merge_boxes_keeps_pages_apart():
    rows = [(1, 72.0, 700.0, 228.6, 8.86), (2, 72.0, 100.0, 228.6, 8.86)]
    assert [b[0] for b in merge_boxes(rows, 0.0, 595.28, 841.89, 8)] == [1, 2]


def test_merge_boxes_clamps_padding_to_the_page():
    out = merge_boxes([(1, 72.0, 2.0, 228.6, 8.86)], 5.0, 595.28, 841.89, 8)
    assert out[0][2] == 0.0


def test_merge_boxes_gives_up_over_the_limit():
    rows = [(1, 72.0 + 30 * i, 100.0 + 30 * i, 20.0, 8.0) for i in range(9)]
    assert merge_boxes(rows, 0.0, 595.28, 841.89, 8) == []


def test_merge_boxes_answers_a_result_exactly_at_the_limit():
    rows = [(1, 72.0 + 30 * i, 100.0 + 30 * i, 20.0, 8.0) for i in range(8)]
    assert len(merge_boxes(rows, 0.0, PAGE_W, PAGE_H, 8)) == 8


def test_merge_boxes_of_nothing_is_nothing():
    assert merge_boxes([], 1.0, PAGE_W, PAGE_H, BOX_LIMIT) == []


def test_built_range_maps_todays_lines_back():
    built = ["a", "b", "c", "d"]
    now = ["x", "a", "b", "c", "d"]  # one line added at the top
    assert built_range(built, now, 2, 4) == (1, 3)


def test_built_range_is_none_when_the_text_moved_away():
    assert built_range(["a", "b"], ["q", "r"], 1, 2) is None


def test_built_range_is_none_when_a_line_of_the_range_is_gone():
    # a line edited inside the range: the build never saw today's text, so there is no box for the whole range
    assert built_range(["a", "b", "c"], ["a", "B", "c"], 1, 3) is None


def test_built_range_is_none_when_a_line_was_taken_out_of_the_range():
    """Its lines are next to one another today, but not in the build, whose box would show the line that went as well."""
    assert built_range(["a", "b", "c", "d"], ["a", "c", "d"], 1, 2) is None
    assert built_range(["a", "b", "c", "d"], ["a", "c", "d"], 2, 3) == (3, 4)


def test_built_range_is_none_when_a_line_was_added_inside_the_range():
    # the range's lines pair, but not next to one another in the build
    assert built_range(["a", "b"], ["a", "new", "b"], 1, 3) is None


def test_built_ranges_answers_built_range_for_every_range_of_one_file():
    """The bound form reads the line diff once and must answer range for range what the plain one does. A pin listing
    asks one range per pin of the file, and the diff does not depend on the range, so reading it per pin walks the
    whole file once per pin - and what a listing keys a kept answer by is this answer
    (limn.builds.mark_store.RangeBoxCache)."""
    built = ["a", "b", "c", "d", "e"]
    now = ["x", "a", "b", "C", "d", "e"]  # one line added at the top and one edited inside
    ask = built_ranges(built, now)
    for lo in range(0, 8):
        for hi in range(lo, 9):
            assert ask(lo, hi) == built_range(built, now, lo, hi), (lo, hi)


def test_built_ranges_of_an_unedited_file_is_the_range_itself():
    """Nothing was edited, so every range stands on its own numbers - including one cut to the file's length."""
    lines = ["a", "b", "c"]
    ask = built_ranges(lines, lines)
    assert [ask(1, 3), ask(2, 2), ask(2, 9), ask(0, 1)] == [(1, 3), (2, 2), (2, 3), (1, 1)]


# ---------------------------------------------------------------- anchor_stands: is a stored range still its pin's text


# A paragraph of three lines between two others; its head and tail are what anchor_of would capture.
STAND = ["Intro line.", "Alpha head sentence starts here.", "middle words", "Alpha tail sentence ends here.", "Next."]
ALPHA = {
    "head": "Alpha head sentence starts here.",
    "tail": "Alpha tail sentence ends here.",
    "head_off": 0,
    "tail_off": 0,
}


def test_anchor_stands_when_head_and_tail_are_on_the_stored_lines():
    """The head at lo and the tail at hi: the stored range is still the pin's text."""
    assert anchor_stands(ALPHA, 2, 4, STAND)


def test_anchor_does_not_stand_when_the_text_moved_away():
    """Five lines added above: the stored numbers now name other text, as a closed pin's do after an edit."""
    moved = ["new"] * 5 + STAND
    assert not anchor_stands(ALPHA, 2, 4, moved)
    assert anchor_stands(ALPHA, 7, 9, moved)


def test_anchor_does_not_stand_on_its_head_alone():
    """The same head line repeated at lo with a different tail after it is another paragraph, not the pin's: a head
    that recurs across a manuscript can land on a stored lo by chance."""
    twin = ["Intro line.", "Alpha head sentence starts here.", "other words", "Another ending.", "Next."]
    assert not anchor_stands(ALPHA, 2, 4, twin)


def test_anchor_does_not_stand_on_its_tail_alone():
    """The tail where hi says but the head rewritten: the range's start is no longer the pin's text."""
    rewritten = ["Intro line.", "A new first sentence.", "middle words", "Alpha tail sentence ends here.", "Next."]
    assert not anchor_stands(ALPHA, 2, 4, rewritten)


def test_anchor_stands_reads_the_offsets_of_comment_lines_at_the_edges():
    """head_off and tail_off move the lines compared inward from lo and hi; an offset that is not an int in 0..9999
    counts as 0, as everywhere an anchor is read."""
    lines = ["% note", "Alpha head sentence starts here.", "Alpha tail sentence ends here.", "% todo"]
    anchor = dict(ALPHA, head_off=1, tail_off=1)
    assert anchor_stands(anchor, 1, 4, lines)
    assert not anchor_stands(dict(anchor, head_off="1"), 1, 4, lines)
    assert anchor_stands(dict(anchor, head_off=True, tail_off=-3), 2, 3, lines)


def test_anchor_stands_matches_a_line_as_line_matching_does():
    """A line of 12 or more characters stands when its first 40 are in the line (an edit at its end keeps it); a
    shorter one only as the whole line - the rule the re-sync's search matches by, so line matching and this judgment
    agree."""
    long_head = "x" * 45
    lines = ["x" * 40 + " edited ending", "end"]
    assert anchor_stands({"head": long_head, "tail": "end"}, 1, 2, lines)
    assert not anchor_stands({"head": "short", "tail": "end"}, 1, 2, ["short line", "end"])
    assert anchor_stands({"head": "short", "tail": "end"}, 1, 2, ["short", "end"])


def test_anchor_does_not_stand_without_a_usable_anchor():
    """No anchor, an empty one (a range of blank lines), a missing or empty head or tail, or one that is not text:
    nothing says the lines are the pin's, so they do not stand."""
    for anchor in (
        None,
        {},
        {"head": ALPHA["head"]},
        {"tail": ALPHA["tail"]},
        dict(ALPHA, tail=""),
        dict(ALPHA, head=7),
    ):
        assert not anchor_stands(anchor, 2, 4, STAND), anchor


def test_anchor_does_not_stand_on_lines_outside_the_file():
    """A stored range past the end of a file that shrank, or one starting before line 1, names no line to compare: the
    line right after the last is none, and line 0 is not the last. An empty anchor line stands on no blank line."""
    short = ["Voles.", "", "Amber."]
    amber, empty = {"head": "Amber.", "tail": "Amber."}, {"head": "", "tail": "Amber."}
    assert anchor_stands(amber, 3, 3, short)
    assert not any(anchor_stands(amber, lo, hi, short) for lo, hi in ((0, 3), (4, 3), (3, 4)))
    assert not anchor_stands(empty, 2, 3, short)
    assert not anchor_stands(ALPHA, 2, 9, STAND)
    assert not anchor_stands(dict(ALPHA, head_off=0), 0, 4, ["Alpha head sentence starts here."] + STAND)


def test_line_map_mark_joins_wrapped_rows_and_keeps_columns_in_page_order():
    """A long left paragraph and the top of the right column appear as two blocks, the higher one first."""
    from limn.pins.location.mark_boxes import line_map_mark

    rows = [(1, (0.1, 0.2 + i * 0.03, 0.3, 0.02)) for i in range(12)]
    rows.append((1, (0.6, 0.1, 0.3, 0.02)))
    assert line_map_mark(rows) == ((1, (0.6, 0.1, 0.3, 0.02)), (1, (0.1, 0.2, 0.3, 0.35)))
    assert not line_map_mark([(i + 1, rows[0][1]) for i in range(BOX_LIMIT + 1)])


def test_an_end_in_a_comment_does_not_close_the_table_around_a_drag():
    """A \\end{table} or a \\begin{table} noted in a comment above or below the dragged row ends and opens nothing: the
    drag is still answered with its table."""
    for note in (r"% \end{table}", r"Pump & 3 \\ % \end{table}", r"% \begin{table}"):
        for at in (2, 3):
            lines = [r"\begin{table}", r"\begin{tabular}{ll}", r"Valve & 4 \\", r"\end{tabular}", r"\end{table}"]
            lines.insert(at, note)
            row = lines.index(r"Valve & 4 \\") + 1
            assert expand_block([*lines, "", "Text."], row, row, ("table",)) == (1, 6, "float"), (note, at)


def split_of(weights, lines, synctex):
    """The two places trace_range names for a drag that SyncTeX puts on one line, or None."""
    traced = trace_range(weights, lines, (synctex, synctex), ("table",))
    assert traced is not None
    return traced.split


def test_synctex_answer_is_unsure_when_its_line_lacks_a_word_printed_in_capitals():
    """The page prints a heading in capitals that the source writes otherwise, so the rest of its words decide, and
    another line may hold them as well. A lower-case word missing from the line says nothing of the kind, nor does a
    word in capitals that the line holds."""
    lines = ["Voles live here.", "", "Voles sleep here."]
    assert split_of([("Voles", 9.0), ("AMBER", 1.0)], lines, 1) == (1, 3)
    assert split_of([("Voles", 9.0), ("amber", 1.0)], lines, 1) is None
    assert split_of([("VOLES", 1.0)], ["VOLES live here.", "", "VOLES sleep here."], 1) is None


def test_the_words_said_again_in_the_answers_own_paragraph_are_no_second_place():
    """The answer is the paragraph, so only a line outside it can be another place."""
    twice = ["Amber Voles sleep.", "Nothing more.", "Amber Voles eat.", "", "Something else."]
    assert split_of([("Amber", 1.0), ("Voles", 1.0)], twice, 5) is None
    apart = [twice[0], "", *twice[2:]]
    assert split_of([("Amber", 1.0), ("Voles", 1.0)], apart, 5) == (3, 1)


def test_an_answer_leans_on_a_macro_only_when_its_own_words_say_less():
    """by_macro asks the caller to look for the words around: needless where the line writes the dragged words too."""
    calls = replace(NO_CALLS, prose={1: "Heron Marsh"})
    for line, leans in ((r"The \plant{} started.", True), (r"The \plant{} at Heron Marsh started.", False)):
        traced = trace_range([("Heron", 1.0), ("Marsh", 1.0)], [line], (1, 1), ("table",), called=calls)
        assert traced is not None
        assert (traced.score, traced.by_macro) == (1.0, leans), line


def test_only_a_figure_a_table_or_an_algorithm_is_a_float():
    """Another environment that --float-envs names is taken whole as well, but its kind is a block."""
    for name, kind in (("figure", "float"), ("table*", "float"), ("algorithm", "float"), ("lemma", "block")):
        lines = [rf"\begin{{{name}}}", "Voles.", rf"\end{{{name}}}"]
        envs = ("figure", "table", "algorithm", "lemma")
        assert expand_block(lines, 2, 2, envs) == (1, 3, kind), name


def test_the_three_innermost_environments_are_rungs_named_from_the_inside():
    """The ladder names the environments around a line innermost first, up to three, and says which are the outer ones.
    One that holds nothing but the next inner one is that one's rung, under the outer name."""
    names = ("figure", "center", "minipage", "quote")
    opened = [line for name in names for line in (rf"\begin{{{name}}}", "x")]
    closed = [line for name in reversed(names) for line in ("x", rf"\end{{{name}}}")]
    levels, _default, _kind = rung_ladder([*opened, "", "Voles.", "", *closed], 10, 10, ("table",))
    assert [(rung["level"], rung["lo"], rung["hi"], rung["label"]) for rung in levels] == [
        ("para", 10, 10, "문단"),
        ("env", 7, 13, "환경 quote"),
        ("env2", 5, 15, "환경 minipage (바깥)"),
        ("env3", 3, 17, "환경 center (바깥 2)"),
    ]
    wrapped = [r"\begin{minipage}", r"\begin{tabular}{l}", "Voles", r"\end{tabular}", r"\end{minipage}"]
    levels, _default, _kind = rung_ladder(wrapped, 3, 3, ("table",))
    assert [(rung["lo"], rung["hi"], rung["label"]) for rung in levels[1:]] == [(1, 5, "환경 minipage")]
    levels, _default, _kind = rung_ladder([*wrapped[:4], "A note.", wrapped[4]], 3, 3, ("table",))
    assert [(rung["lo"], rung["hi"]) for rung in levels[1:]] == [(2, 4), (1, 6)]


def test_a_float_around_another_of_its_name_ends_at_its_own_end():
    """An environment opened again inside itself ends first: the outer one's range goes on to the outer \\end."""
    begin, end = r"\begin{table}", r"\end{table}"
    assert expand_block([begin, begin, "Valve", end, begin, end, "Pump", end, end], 1, 1, ("table",)) == (1, 8, "float")


def test_an_end_of_the_document_counts_where_it_is_code():
    """An \\end{document} shown by \\verb, in a comment or after a doubled backslash ends nothing, and one after any of
    these on its line does, unless the comment or a \\verb that never closes holds it."""
    end = r"\end{document}"
    for before in (
        "",
        "Voles. ",
        r"\% ",
        r"\end{table}",
        r"\begin{document}",
        r"\verb|%| ",
        r"\verb||",
        r"\verbatimx ",
        r"\verb*|%|",
        r"\verb|\end{document}|",
    ):
        assert end_document_at(before + end + " % done") == len(before), before
    for line in (
        "% " + end,
        "\\" + end,
        rf"\verb|{end}|",
        rf"\verb*x{end}x",
        rf"\verb|{end}",
        r"\verb",
        r"\verb*",
        r"\end{table}",
        rf"\verbatimx|%|{end}",
    ):
        assert end_document_at(line) == -1, line


def test_a_run_in_heading_wins_a_tie_only_over_a_body_with_fewer_of_the_words():
    """TeX sets a \\paragraph's heading in the line SyncTeX names by its body, so words of the heading alone are the
    heading's. When the body holds as many of them, SyncTeX's answer stands, and so it does below a heading of its own
    line or beside a heading that does not end right above it."""
    weights = [("Amber", 1.0), ("Voles", 1.0)]
    for lines, synctex, line in (
        ((r"\paragraph{Amber Voles}", "They live here."), 2, 1),
        (("Before.", "", r"\subparagraph{Amber Voles}", "They live here."), 4, 3),
        ((r"\paragraph{Amber Voles}", "Amber Voles live here."), 2, 2),
        ((r"\paragraph{Amber}", "Voles live here."), 2, 2),
        ((r"\section{Amber Voles}", "They live here."), 2, 2),
    ):
        traced = trace_range(weights, lines, (synctex, synctex), ("table",))
        assert traced is not None
        assert traced.raw_lo == line, lines


def test_a_comment_after_a_row_end_is_no_text_of_the_row():
    """\\\\ ends a table's row, so the % after it starts a comment: only a % after an odd number of backslashes is
    printed. An \\\\end noted there ends no table, so a drag on the row below is answered with the table around it."""
    for line, code in (
        (r"Pump & 3 \\% the heated floor", r"Pump & 3 \\"),
        (r"Pump & 3 \\[2pt] % old", r"Pump & 3 \\[2pt] "),
        (r"heated by 3\% of it", r"heated by 3\% of it"),
        (r"heated \\\% of it % note", r"heated \\\% of it "),
        (r"% \\% all of it", ""),
        ("no comment", "no comment"),
    ):
        assert strip_comment(line) == code, line
    table = (r"\begin{table}", r"\begin{tabular}{ll}", r"Pump & 3 \\% \end{table}", r"Valve & 4 \\")
    lines = [*table, r"\end{tabular}", r"\end{table}", "", *["Another line of text."] * 8]
    traced = trace_range([("valve", 0.25)], lines, (4, 4), ("table",))
    assert traced is not None
    assert (traced.default_level[:3], traced.lo, traced.hi) == ("env", 1, 6)


ENVS = ("figure", "table", "equation")
# A front matter and a first section without a blank line, as the classes' own templates write them.
FRONT = (
    r"\documentclass{article}",  # 1
    r"\begin{document}",  # 2
    r"\title{Velvet Ibex",  # 3
    r"  on the Moor}",  # 4
    r"\author[a]{Amber Vole\thanks{Heron Institute}}",  # 5
    r"\affiliation{Marten College} \email{alice@example.com}",  # 6
    r"\begin{abstract}",  # 7
    r"\emph{Cinnamon} otters swim",  # 8
    r"in cold water.",  # 9
    r"\end{abstract}",  # 10
    r"\maketitle",  # 11
    r"\appendix",  # 12
    r"\section{Cobalt Gecko}",  # 13
    r"\label{sec:gecko}",  # 14
    r"\emph{Ochre} badgers dig",  # 15
    r"\textbf{deep burrows.}",  # 16
    r"\paragraph{Sable Finch}",  # 17
    r"sings at dawn.",  # 18
    r"\end{document}",  # 19
)


def test_a_command_of_the_front_matter_is_a_paragraph_of_its_own():
    """A drag on the title, an author or an affiliation is answered with that command and its arguments, not with every
    line down to \\maketitle, though no blank line parts them; two of them dragged are answered with both. The abstract
    stays one paragraph though a line of it begins with a command, and the line of \\maketitle, which SyncTeX names for
    all of them, keeps the paragraph around it."""
    for raw, para in (
        ((3, 3), (3, 4)),
        ((4, 4), (3, 4)),
        ((5, 5), (5, 5)),
        ((6, 6), (6, 6)),
        ((4, 5), (3, 5)),
        ((8, 8), (8, 9)),
        ((11, 11), (3, 12)),
    ):
        _levels, default, kind = rung_ladder(FRONT, *raw, ENVS)
        assert (default["lo"], default["hi"], kind) == (*para, "paragraph"), raw


def test_a_heading_is_a_paragraph_of_its_own():
    """A drag on a heading is answered with the heading and its label, not with the text right below or the command right
    above. A drag that goes on into the text holds both and nothing above, and a \\paragraph is set in one line with its text."""
    for raw, para in (((13, 13), (13, 14)), ((14, 14), (13, 14)), ((13, 15), (13, 16)), ((17, 17), (17, 18))):
        _levels, default, _kind = rung_ladder(FRONT, *raw, ENVS)
        assert (default["lo"], default["hi"]) == para, raw


def test_a_word_of_a_block_tex_reads_whole_is_on_the_line_that_writes_it():
    """TeX sets a title at \\maketitle and a beamer frame at its \\end, and SyncTeX names that line for each of their
    words. Every word of the block tells its line, too short or too common to weigh as it may be, and a word on two of
    its lines tells none."""
    assert whole_blocks(FRONT, 11) == [(1, 11)]
    assert whole_blocks(FRONT, 9) == whole_blocks(FRONT, 10) == []
    for text, at in (
        ("the", (4, 4)),
        ("Moor", (4, 4)),
        ("Velvet Ibex on th", (3, 4)),
        ("AMBER VOLE", (5, 5)),
        ("Marten College", (6, 6)),
        ("otters", (8, 8)),
        ("in", (9, 9)),
        ("In", None),
        ("Heron Marten", None),
        ("", None),
    ):
        assert said_once(FRONT, whole_blocks(FRONT, 11), text) == at, text
    frame = [r"\title[Ibex]{Velvet Ibex}", r"\begin{frame}{Ibex}", r"\titlepage", "Two owls, two", r"\end{frame}"]
    assert whole_blocks(frame, 5) == [(2, 5), (1, 5)]
    assert said_once(frame, whole_blocks(frame, 5), "owls") == (4, 4)
    assert said_once(frame, whole_blocks(frame, 5), "Velvet") == (1, 1)
    assert said_once(frame, whole_blocks(frame, 5), "two") == (4, 4)
    assert said_once([*frame[:4], "two", frame[4]], [(2, 6)], "two") is None


def test_names_set_side_by_side_are_on_the_lines_of_all_their_commands():
    """A class sets the authors in one row with marks and an "and" between them, which no line of the source writes: the
    names are found one by one, and the answer goes from the first to the last. Fewer than most of the words found place
    nothing."""
    lines = (
        r"\title{Ibex}",
        r"\author{Amber Vole}",
        r"\affiliation{Marten College}",
        r"\author{Bram Heron}",
        r"\maketitle",
    )
    assert said_once(lines, [(1, 5)], "Amber Vole 1 and Bram Heron 2") == (2, 4)
    assert said_once(lines, [(1, 5)], "Amber Vole met the other two of them") is None


def test_a_run_of_the_drags_words_is_followed_as_far_as_the_block_writes_it():
    """ "stone marten" stands on two lines and tells no place; with the word behind it, it stands on one."""
    lines = (r"\author{stone marten}", r"\author{stone marten hall}", r"\maketitle")
    assert said_once(lines, [(1, 3)], "1 stone marten hall 2") == (2, 2)


PARAGRAPHS = ["Heat is lost.", "", "The wall is warm.", "", "The roof is cold."]


def test_a_range_that_leaves_words_of_another_file_out_is_a_weak_match():
    """The rows of the ladder say how much of the box they hold as before, but the match is not said to hold all of it."""
    traced = known_range(PARAGRAPHS, 3, 3, (), lambda lo, hi: 1.0, is_part=True)
    assert (traced.lo, traced.hi, traced.weak, traced.split, traced.score) == (3, 3, True, None, 0.99)
    traced = known_range(PARAGRAPHS, 3, 3, (), lambda lo, hi: 0.6, is_part=True)
    assert (traced.weak, traced.score) == (True, 0.6)


def test_a_range_beside_which_another_line_is_named_warns_of_that_line_alone():
    """One warning a pin: the line of this file, which the reader can go and look at."""
    traced = known_range(PARAGRAPHS, 3, 3, (), lambda lo, hi: 0.6, 5, is_part=True)
    assert (traced.weak, traced.split) == (False, (3, 5))
    traced = known_range(PARAGRAPHS, 3, 3, (), lambda lo, hi: 1.0)
    assert (traced.weak, traced.split, traced.score) == (False, None, 1.0)
