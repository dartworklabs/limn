"""PDF drags can follow text between two letters or collect only letters inside the dragged rectangle."""

import json
from pathlib import Path

import pytest

import helpers_js
from helpers import run_node


@pytest.fixture(scope="module")
def passage():
    """Exercise the viewer's actual line layout and cluster geometry with a fixed-width, five-point font advance, the two
    readers of the words under a link, and what a page's text gives the rules for captions and references."""
    js = Path(__file__).resolve().parents[1] / "js"
    flow, selection, fold, names, references = helpers_js.module_texts(
        [
            js / "pdf" / "flow.ts",
            js / "pdf" / "view-passage.ts",
            js / "platform" / "text-fold.ts",
            js / "pdf" / "view-page-text.ts",
            js / "pdf" / "flow-printed-references.ts",
        ]
    )
    constants = (
        "PASSAGE_LIMIT",
        "SEARCH_BREAK",
        "SEARCH_CJK",
        "SEARCH_LATIN",
        "SEARCH_UNSPACED",
        "SEARCH_EDGE_POINTS",
        "SEARCH_GUTTER",
        "SEARCH_NUMBER",
        "SEARCH_PITCH",
        "SEARCH_MARK",
        "SEARCH_RAGGED",
        "SEARCH_STACK",
        "SEARCH_WORDS",
        "SEARCH_DIGITS",
        "SLANT_MAX",
        "TURN_MIN",
    )
    source = [helpers_js.module_declaration(flow, name) for name in constants]
    source.extend(
        helpers_js.module_declaration(selection, name)
        for name in (
            "LONE_LINE_MIN",
            "PARAGRAPH_INDENT",
            "PITCH_JOIN",
            "PITCH_MAX",
            "PRESS_REACH",
            "PRESS_REACH_BETWEEN",
            "passagePages",
            "widestPitches",
        )
    )
    for module in (flow, selection, fold):
        source.extend(
            module[fn.start : fn.end] for fn in helpers_js.top_level_functions(module) if fn.name != "searchMeasure"
        )
    source.extend(
        module[fn.start : fn.end]
        for module, name in (
            (names, "wordsIn"),
            (references, "flowUnder"),
            (references, "pageRows"),
            (references, "pageMentions"),
            (references, "pageReferences"),
        )
        for fn in helpers_js.top_level_functions(module)
        if fn.name == name
    )
    source.append("""
        function searchMeasure(text) { return Array.from(text).length; }
        function run(str, x, baseline, hasEOL = true) {
          return {str, transform: [10, 0, 0, 10, x, baseline], width: searchMeasure(str) * 5, hasEOL};
        }
        function page(...items) {
          const lines = searchLines(items);
          return {items, lines, flow: searchFlow(lines), vt: [1, 0, 0, -1, 0, 100], w: 100, h: 100, styles: {}};
        }
        const body = page(run('ABCDEFGHIJ', 10, 82), run('klmnopqrst', 10, 70));
    """)
    script = "\n".join(source)

    def select(expression):
        show = "\nPromise.resolve(" + expression + ").then(value => console.log(JSON.stringify(value)));"
        return json.loads(run_node(script + show))

    return select


def test_drag_direction_determines_reading_order_but_not_the_rectangle(passage):
    # The first line is at y=10..20, the second at 22..32. Start and end inside the third and eighth letters.
    forward, backward = passage("[true, false].map(direction => passageChoices(body, [.22, .14, .26, .14], direction))")
    assert forward["text"]["quote"] == "CDEFGHIJ klmnopqr"
    assert backward["text"]["quote"] == "HIJ klm"
    assert forward["inside"] == backward["inside"]
    assert forward["inside"]["quote"] == "CDEFGH mnopqr"
    assert forward["text"]["pieces"][0] == pytest.approx([0.2, 0.1, 0.4, 0.1])
    assert forward["text"]["pieces"][1] == pytest.approx([0.1, 0.22, 0.4, 0.1])
    assert forward["inside"]["pieces"][1] == pytest.approx([0.2, 0.22, 0.3, 0.1])


def test_a_font_that_gives_no_height_is_selected_like_any_other(passage):
    """LibreOffice may write an ascent and a descent of 0 for the fonts of a Word document. Their lines are read as a font
    without heights is, not left out as lines of no height."""
    flat, plain = passage("""[{ascent: 0, descent: 0}, {}].map(style => {
      const items = [run('ABCDEFGHIJ', 10, 82), run('klmnopqrst', 10, 70)].map(item => ({...item, fontName: 'f'}));
      return passageChoices({...page(...items), styles: {f: style}}, [.22, .14, .26, .14], true);
    })""")
    assert flat == plain
    assert (flat["text"]["quote"], flat["inside"]["quote"]) == ("CDEFGHIJ klmnopqr", "CDEFGH mnopqr")


def test_letters_slanted_for_want_of_an_italic_are_selected_as_upright_ones(passage):
    """Word and LibreOffice slant an upright font that has no italic, as no Hangul font has. Such a line, or a word of it
    in an upright line, is selected where the upright letters would stand; text skewed further is a drawing."""
    upright, slanted, word, skewed = passage("""[[0, 0], [3.5, 3.5], [0, 3.5], [6, 6]].map(([one, other]) => {
      const slant = (item, by) => ({...item, transform: [10, 0, by, 10, item.transform[4], item.transform[5]]});
      const p = page(slant(run('ABCDE', 10, 82, false), one), slant(run('FGHIJ', 35, 82), other),
                     slant(run('klmnopqrst', 10, 70), other));
      return passageChoices(p, [.22, .14, .26, .14], true);
    })""")
    assert upright["text"]["quote"] == "CDEFGHIJ klmnopqr"
    assert slanted == word == upright
    assert skewed == {"text": None, "inside": None}
    paragraphs = passage("""(() => {
      const last = {...run('NOPQRS', 25, 58), transform: [10, 0, 3.5, 10, 25, 58]};
      const p = page(run('ABCDEFGHIJ', 10, 82), run('klm', 10, 70), last);
      return passageChoices(p, [.12, .14, .26, .24], true).text?.quote ?? null;
    })()""")
    assert paragraphs == "ABCDEFGHIJ klm NOP"


def test_double_spaced_lines_are_one_text_on_a_page_set_that_way(passage):
    """Word's double spacing of a Hangul font puts lines 2.6 em and more apart. A drag follows the text there, and a
    single gap as wide on a page set closer still ends it."""
    quotes = passage("""[[90, 64, 38, 12], [90, 78, 66, 40]].map(([one, two, three, four]) => {
      const p = page(run('ABCDEFGHIJ', 10, one), run('KLMNOPQRST', 10, two), run('uvwxyzabcd', 10, three),
                     run('efghijklmn', 10, four));
      const top = (100 - three) / 100 - .03;
      return passageChoices(p, [.12, top, .2, (three - four) / 100], true).text?.quote ?? null;
    })""")
    assert quotes == ["uvwxyzabcd efghi", None]


def test_fragmented_runs_keep_case_ligatures_and_explicit_spaces(passage):
    result = passage("""passageChoices(page(run('Aﬁ', 10, 82, false), run('한글  X', 20, 82)),
                                       [.16, .12, .28, .06], false)""")
    assert result["text"]["quote"] == "ﬁ한글 X"
    assert result["inside"] == result["text"]
    assert result["text"]["pieces"][0] == pytest.approx([0.15, 0.1, 0.3, 0.1])


def test_blank_endpoints_and_disjoint_columns_do_not_join_text(passage):
    blank = passage("passageChoices(body, [.20, .04, .3, .15], true)")
    assert blank["text"] is None
    assert blank["inside"]["quote"] == "CDEFGH"
    columns = passage("passageChoices(page(run('ABC', 10, 82, false), run('XYZ', 70, 82)), [.11, .12, .73, .06], true)")
    assert columns["text"] is None
    assert columns["inside"]["quote"] == "ABC XYZ"
    assert len(columns["inside"]["pieces"]) == 2
    staggered = passage("passageChoices(page(run('ABC', 10, 82), run('XYZ', 70, 70)), [.11, .12, .73, .18], true)")
    assert staggered["text"] is None


def test_unsupported_angles_or_excessive_text_leave_area_selection_available(passage):
    results = passage("""[
      page({...run('ABC', 10, 82), transform: [0, 10, -10, 0, 10, 82]}),
      page({...run('ABC', 10, 82), dir: 'rtl'}),
      page(run('x'.repeat(10000), 10, 82)),
      page(...Array(9000).fill(run('', 10, 82)), run('ABC', 10, 82)),
    ].map(candidate => passageChoices(candidate, [.11, .12, .13, .06], true))""")
    assert results == [{"text": None, "inside": None}] * 4


def test_interleaved_cells_follow_the_dragged_column_in_visual_order(passage):
    result = passage("""(() => {
      const table = page(run('ABCDE', 10, 82, false), run('other', 65, 82),
                         run('FGHI', 10, 68, false), run('wrong', 65, 68),
                         run('JKLM', 10, 54, false), run('cells', 65, 54));
      return [passageChoices(table, [.17, .14, .11, .28], true),
              passageChoices(table, [.17, .14, .11, .28], false),
              passageChoices(table, [.67, .14, .11, .28], true),
              passageChoices(table, [.17, .14, .61, .28], true)];
    })()""")
    forward, backward, neighbor, diagonal = result
    assert forward["text"]["quote"] == "BCDE FGHI JKLM"
    assert backward["text"]["quote"] == "DE FGHI JK"
    assert neighbor["text"]["quote"] == "other wrong cel"
    assert forward["inside"] == backward["inside"]
    assert len(forward["text"]["pieces"]) == 3
    assert all(x + width <= 0.35 for x, _, width, _ in forward["text"]["pieces"])
    assert diagonal["text"] is None


def test_pointer_crosses_word_and_line_spacing_without_losing_the_passage(passage):
    result = passage("""(() => {
      const p = page(run('ABC DEF', 10, 82), run('GH IJKL', 10, 67));
      return Array.from({length: 101}, (_, i) => {
        const dx = .27 * i / 100, dy = .15 * i / 100;
        return passageChoices(p, [.12, .15, dx, dy], true).text?.quote || null;
      });
    })()""")
    assert all(result)
    assert result[-1] == "ABC DEF GH IJK"


def test_text_cursor_and_selection_agree_on_gutters_and_readable_gaps(passage):
    hits = passage("""(() => {
      const p = page(run('ABC DEF', 10, 82, false), run('end', 70, 82), run('GHIJK', 10, 67));
      return [[.12, .15], [.275, .15], [.25, .226], [.58, .15], [.245, .04], [.27, .6]]
        .map(([x,y]) => [passageTextAt(p, x, y), !!passageChoices(p, [x,y,0,0], true).text]);
    })()""")
    assert hits == [[True, True]] * 3 + [[False, False]] * 3


def test_visual_fallback_never_bridges_a_tall_gap_or_an_ambiguous_row(passage):
    result = passage("""[
      page(run('ABCD', 10, 82), run('EFGH', 10, 42)),
      page(run('ABCD', 10, 82), run('EFGH', 10, 67), run('IJKL', 10, 67), run('MNOP', 10, 52)),
    ].map((p,i) => passageChoices(p, [.12, .15, .14, i ? .3 : .4], true).text)""")
    assert result == [None, None]


def test_interline_gap_above_a_short_last_line_keeps_the_first_line(passage):
    hits = passage("""(() => {
      const p = page(run('ABCDEFGHIJ', 10, 82), run('xyz', 10, 67));
      return [.225, .3].map(y => passageChoices(p, [.12, .15, .32, y - .15], true).text?.quote || null);
    })()""")
    assert hits == ["ABCDEFG", None]


def test_spaced_table_rows_keep_the_column_across_every_pointer_step(passage):
    """Tables with enlarged struts can have a line pitch of two em even with ordinary text."""
    frames = passage("""(() => {
      const p = page(run('06:00', 10, 82, false), run('23.0', 65, 82),
                     run('08:00', 10, 62, false), run('24.0', 65, 62),
                     run('10:00', 10, 42, false), run('26.2', 65, 42));
      return Array.from({length: 44}, (_, i) => {
        const t = (i + 1) / 44;
        return passageChoices(p, [.11, .15, .23*t, .4*t], true).text?.quote || null;
      });
    })()""")
    assert all(frames)
    assert frames[-1] == "06:00 08:00 10:00"


def test_lines_numbered_in_the_left_margin_after_their_text_stay_selectable(passage):
    """The lineno package writes a line's number after the line's text, in the margin to its left. The number is a
    piece of its own, so the drag follows the text and the quote leaves the numbers out."""
    result = passage("""(() => {
      const p = page(run('ABCDEFGHIJ', 20, 82, false), run('1', 10, 82),
                     run('klmnopqrst', 20, 70, false), run('2', 10, 70));
      return [passageChoices(p, [.32, .14, .26, .14], true), passageTextAt(p, .45, .15)];
    })()""")
    choices, over_text = result
    assert choices["text"]["quote"] == "CDEFGHIJ klmnopqr"
    assert over_text is True


def test_a_drag_follows_the_indented_paragraph_after_a_short_last_line(passage):
    """A paragraph's last line ends early and the next one's first line is indented, so the two share no edge and no
    centre. One drag still reaches from a paragraph through the next ones, in either direction, whether the last line
    ends beyond the indent or before it."""
    result = passage("""(() => {
      const quote = (p, frac, downhill = true) => passageChoices(p, frac, downhill).text?.quote ?? null;
      const ending = str => page(run('ABCDEFGHIJ', 10, 82), run(str, 10, 70), run('MNOPQRST', 25, 58),
                                 run('uvw', 10, 46), run('YZABCDEF', 25, 34));
      return ['klmno', 'kl'].map(str => {
        const p = ending(str);
        return [quote(p, [.12, .14, .5, .24]), quote(p, [.32, .14, .2, .24], false), quote(p, [.12, .14, .5, .48]),
                quote(p, [.12, .26, .32, .12]), quote(p, [.12, .26, .02, .24])];
      });
    })()""")
    for short, (forward, backward, three, from_last, between) in zip(("klmno", "kl"), result, strict=True):
        assert forward == "ABCDEFGHIJ %s MNOPQRST" % short
        assert backward == "IJ %s MN" % short
        assert three == "ABCDEFGHIJ %s MNOPQRST uvw YZABCDEF" % short
        assert from_last == "%s MNOP" % short
        assert between == "%s MNOPQRST u" % short


def test_an_indent_joins_only_whole_lines_of_one_column_at_one_pitch(passage):
    """What the indent allows stays inside a column: not a line further in than an indent, a neighbouring column, a line
    of another size, one across a wide gap, or the cells of a table, written row by row, that an indent would bridge."""
    result = passage("""[
      page(run('ABCDEFGHIJ', 10, 82), run('klm', 10, 70), run('NOPQRS', 37, 58)),
      page(run('ABCDEFGHIJ', 10, 82), run('klm', 10, 70), run('NOPQRS', 60, 58)),
      page(run('ABCDEFGHIJ', 10, 82), run('klm', 10, 70), {...run('NOPQRS', 25, 58), transform: [7, 0, 0, 7, 25, 58]}),
      page(run('ABCDEFGHIJ', 10, 82), run('klm', 10, 70), run('NOPQRS', 25, 44)),
      page(run('ABC', 10, 82, false), run('one', 70, 82), run('DEFGHI', 22, 70, false), run('two', 70, 70)),
      page(run('ABC', 10, 82), run('one', 70, 82), run('DEFGHI', 22, 70), run('two', 70, 70)),
    ].map((p, i) => {
      const [x, y] = [[.385, .37], [.62, .37], [.26, .38], [.27, .51], [.28, .25], [.28, .25]][i];
      return passageChoices(p, [.12, .14, x - .12, y - .14], true).text?.quote ?? null;
    })""")
    assert result == [None] * 6


def test_a_type_size_change_ends_what_an_indent_joins(passage):
    """A footnote in eight points under ten-point text, and a heading a little larger than the paragraph below it, are
    within the sizes a table's row may mix. At an indent's distance they are still other text, also when the drag only
    passes from one to the other."""
    result = passage("""(() => {
      const sized = (size, str, x, y) => ({...run(str, x, y), transform: [size, 0, 0, size, x, y]});
      const note = page(run('ABCDEFGHIJ', 10, 82), run('klm', 10, 70), sized(8, 'NOPQRS', 25, 58));
      const head = page(sized(12, 'ABC', 10, 82), run('DEFGHIJK', 25, 66), run('lmnop', 10, 54));
      const quote = (p, x, y) => passageChoices(p, [.12, .14, x - .12, y - .14], true).text?.quote ?? null;
      return [quote(note, .13, .27), quote(note, .42, .4), quote(head, .53, .32), quote(head, .33, .44)];
    })()""")
    assert result == ["ABCDEFGHIJ k", None, None, None]


def test_a_line_that_a_formula_took_apart_stays_joined_as_before(passage):
    """A formula inside a line can leave its text in two lines side by side. The one at the margin does not break a
    drag whose two ends share the stretch of the column that the other is in."""
    result = passage("""(() => {
      const p = page(run('ABCDEFGHIJKLMNOP', 10, 82), run('qrs', 10, 70), run('TUVWXYZ', 55, 69),
                     run('abcdefg', 55, 58));
      return passageChoices(p, [.57, .14, .3, .24], true).text?.quote ?? null;
    })()""")
    assert result == "JKLMNOP TUVWXYZ abcdefg"


def test_paragraphs_of_a_numbered_manuscript_join_without_their_numbers(passage):
    """A review copy's line numbers are pieces beside the text, but the text is still one whole line. Two paragraphs
    join over them, and a table's rows that are numbered too stay apart."""
    result = passage("""(() => {
      const numbered = (str, x, y, n) => [run(str, x, y, false), run(String(n), 2, y)];
      const p = page(...numbered('ABCDEFGHIJ', 20, 82, 1), ...numbered('kl', 20, 70, 2),
                     ...numbered('MNOPQRST', 35, 58, 3));
      const table = page(run('ABC', 20, 82, false), run('one', 80, 82, false), run('1', 2, 82),
                         run('DEFGHI', 32, 70, false), run('two', 80, 70, false), run('2', 2, 70));
      const quote = (p, frac, down = true) => passageChoices(p, frac, down).text?.quote ?? null;
      return [quote(p, [.22, .14, .5, .24]), quote(p, [.22, .26, .5, .12]), quote(table, [.22, .14, .2, .12])];
    })()""")
    assert result == ["ABCDEFGHIJ kl MNOPQRST", "kl MNOPQRST", None]


def test_the_column_under_a_point_is_as_wide_as_its_widest_line(passage):
    """On a page set in two columns a point names its column's edges, wherever down the page it is and however short the
    line under it, and the page number between the columns belongs to neither; a title across both names none, nor does a
    page set in one column."""
    result = passage("""(() => {
      const rows = [70, 60, 50, 40, 30];
      const title = run('A TITLE ACROSS BOTH', 5, 90);
      const two = page(title, ...rows.map(y => run(y === 50 ? 'AB' : 'ABCDEFGH', 5, y)),
                       ...rows.map(y => run(y === 40 ? 'uvwxyzab' : 'uvw', 55, y)));
      const one = page(title, ...rows.map(y => run('ABCDEFGHIJKLMNOP', 5, y)));
      const numbered = page(...rows.flatMap(y => [run('ABCDEFGH', 5, y), run('uvwxyzab', 55, y)]), run('7', 47.5, 5));
      return [[.1, .5], [.3, .98], [.9, .5], [.1, .1]].map(([x, y]) => columnAt(two, x, y))
        .concat([columnAt(one, .1, .5), columnAt(numbered, .1, .5), columnAt(numbered, .9, .5)]);
    })()""")
    assert result[0] == result[1] == result[5] == pytest.approx([0.05, 0.45])
    assert result[2] == result[6] == pytest.approx([0.55, 0.95])
    assert result[3:5] == [None, None]


def test_a_press_on_any_line_of_a_paragraph_is_a_drag_over_all_of_it(passage):
    """The stroke runs from the paragraph's first letter to its last, the last line shorter than the first or not, and
    stops at the next paragraph; a press in the white space over the paragraph or beside its short last line means it."""
    quotes = passage("""(() => {
      const p = page(run('ABCDEFGHIJKLMNOP', 5, 88), run('abcdefghijklmnop', 5, 76), run('qrs', 5, 64),
                     run('ABCDEFGHIJKLMNOP', 5, 40), run('tuvwxyzabcdefghi', 5, 28));
      return [[.2, .08], [.7, .2], [.07, .32], [.6, .34], [.3, .45], [.3, .68], [.3, .95]].map(([x, y]) => {
        const stroke = paragraphStroke(p, x, y);
        return stroke && passageText(p, stroke.frac, stroke.downhill).quote;
      });
    })()""")
    first, second = "ABCDEFGHIJKLMNOP abcdefghijklmnop qrs", "ABCDEFGHIJKLMNOP tuvwxyzabcdefghi"
    assert quotes == [first, first, first, first, second, second, None]


def test_a_press_on_text_set_flush_left_takes_the_lines_its_words_wrapped_over(passage):
    """A line ends short of the widest one where the next word did not fit there. A line with room for the next line's
    first word was ended on purpose: it is a list's or a paragraph's end."""
    quotes = passage("""(() => {
      const wrapped = page(run('AB CDE FGHI', 5, 88), run('klmnop qr stuvw', 5, 76), run('xyz', 5, 64),
                           run('Another one', 5, 52));
      const list = page(run('AB CDE FG', 5, 88), run('klmnop qr stuvwxyz', 5, 76), run('xy', 5, 64));
      return [[wrapped, .08], [wrapped, .32], [wrapped, .44], [list, .08]].map(([p, y]) => {
        const stroke = paragraphStroke(p, .1, y);
        return stroke && passageText(p, stroke.frac, stroke.downhill).quote;
      });
    })()""")
    first = "AB CDE FGHI klmnop qr stuvw xyz"
    assert quotes == [first, first, "Another one", "AB CDE FG"]


def test_a_press_on_a_cell_or_a_short_label_is_no_paragraph(passage):
    """A cell with others beside it and a line of a few letters keep the small box around the point, which the table's
    or the figure's own source answers; a heading alone in its row is a paragraph."""
    strokes = passage("""(() => {
      const p = page(run('Room A', 5, 80, false), run('21.4 C', 60, 80), run('0.5', 40, 60), run('A heading here', 5, 30));
      return [[.1, .18], [.7, .18], [.42, .38], [.2, .68]].map(([x, y]) => !!paragraphStroke(p, x, y));
    })()""")
    assert strokes == [False, False, False, True]


def test_two_columns_of_indented_paragraphs_never_mix(passage):
    """Each column's paragraphs join without a word of the other, whichever column the PDF wrote first, and a drag from
    one column down into the other joins nothing."""
    result = passage("""(() => {
      const left = [run('ABCDEF', 10, 82), run('gh', 10, 70), run('IJKL', 20, 58)];
      const right = [run('uvwxyz', 60, 82), run('st', 60, 70), run('opqr', 70, 58)];
      return [[...left, ...right], [...right, ...left]].map(items => {
        const p = page(...items);
        return [[.12, .14, .26, .24], [.62, .14, .26, .24], [.12, .14, .76, .24]]
          .map(frac => passageChoices(p, frac, true).text?.quote ?? null);
      });
    })()""")
    assert result == [["ABCDEF gh IJKL", "uvwxyz st opqr", None]] * 2


def test_a_word_in_another_size_does_not_end_what_an_indent_joins(passage):
    """A word of code in a font scaled to match, at a line's end or in the middle of a drag, is not a change of size."""
    result = passage("""(() => {
      const code = (str, x, y) => ({...run(str, x, y), transform: [10.4, 0, 0, 10.4, x, y]});
      const p = page(run('ABCDEFGHIJ', 10, 82), run('klm ', 10, 70, false), code('no', 30, 70), run('PQRSTU', 25, 58));
      return passageChoices(p, [.12, .14, .3, .24], true).text?.quote ?? null;
    })()""")
    assert result == "ABCDEFGHIJ klm no PQRS"


def test_a_numbered_line_that_ends_or_starts_with_a_superscript_joins(passage):
    """PDF.js ends the line at a raised citation, so the number after it is a line of its own; and a line that starts
    with one stands higher than its number. The number is still no text of the drag."""
    result = passage("""(() => {
      const raised = (str, x, y, eol) => ({...run(str, x, y + 4, eol), transform: [7, 0, 0, 7, x, y + 4]});
      const ends = page(run('ABCDEFGHIJ', 30, 82, false), run('1', 22, 82), run('kl', 30, 70, false),
                        raised('9', 40, 70, true), run('2', 22, 70), run('MNOPQRST', 45, 58, false), run('3', 22, 58));
      const starts = page(raised('14', 30, 82, false), run('CDEFGHI', 40, 82, false), run('1', 22, 82),
                          run('kl', 30, 70, false), run('2', 22, 70), run('MNOPQRST', 45, 58, false), run('3', 22, 58));
      return [ends, starts].map(p => passageChoices(p, [.47, .14, .3, .24], true).text?.quote ?? null);
    })()""")
    assert result == ["DEFGHIJ kl9 MNOPQRS", "DEFGHI kl MNOPQRS"]


def test_an_end_that_a_formula_took_apart_still_reaches_the_next_paragraph(passage):
    """Only the two lines at the paragraph's break need the margin. A drag may start in a line that is in two pieces."""
    result = passage("""(() => {
      const p = page(run('ABCDEFG', 10, 82, false), run('hij', 70, 82), run('klmnop', 10, 70), run('QRSTUV', 25, 58));
      return passageChoices(p, [.12, .14, .3, .24], true).text?.quote ?? null;
    })()""")
    assert result == "ABCDEFG klmnop QRST"


def test_the_next_column_s_numbers_do_not_cut_a_numbered_column(passage):
    """In two columns the right one's numbers may reach over the end of the left one's lines."""
    result = passage("""(() => {
      const row = (str, x, y, n, at) => [run(str, x, y, false), run(String(n), at, y)];
      const p = page(...row('ABCDEFGH', 10, 82, 1, 2), ...row('IJKLMNOP', 10, 70, 2, 2),
                     ...row('uvwxyz', 60, 82, 13, 47), ...row('uvwxyz', 60, 70, 14, 47));
      return passageChoices(p, [.12, .14, .25, .12], true).text?.quote ?? null;
    })()""")
    assert result == "ABCDEFGH IJKLMN"


def test_numbers_in_the_right_margin_stay_out_of_a_drag(passage):
    """Some manuscripts have their numbers to the right of the text, where a wide one stands less than a font size from a
    full line. A drag over the lines quotes the text alone, on into the next indented paragraph, and one down the numbers
    quotes the numbers."""
    result = passage("""(() => {
      const number = (n, y) => ({...run(String(n), 90 - 3 * String(n).length, y), transform: [6, 0, 0, 6, 0, y].with(4, 90 - 3 * String(n).length),
                                 width: 3 * String(n).length});
      const p = page(run('ABCDEFGHIJK', 20, 82, false), number(118, 82), run('kl', 20, 70, false), number(119, 70),
                     run('MNOPQRST', 35, 58, false), number(120, 58));
      const quote = (...frac) => passageChoices(p, frac, true).text?.quote ?? null;
      return [quote(.22, .14, .5, .24), quote(.22, .14, .05, .12), quote(.82, .16, .06, .12)];
    })()""")
    assert result == ["ABCDEFGHIJK kl MNOPQRST", "ABCDEFGHIJK kl", "118 119"]


def test_the_letters_of_a_large_figure_leave_the_text_beside_it_selectable(passage):
    """A plot of thousands of labels stands on many a page with ordinary text. A drag over that text follows it, and one
    from the text into the labels follows none of them."""
    result = passage("""(() => {
      const labels = Array.from({length: 3000}, (_, i) => run('7', 10 + (i % 50) * 1.6, 50 - Math.floor(i / 50) * .8));
      const p = page(run('ABCDEFGHIJ', 10, 82), run('klmnopqrst', 10, 70), ...labels);
      return [p.lines.length, ...[[.22, .14, .26, .14], [.22, .14, .26, .6]]
        .map(frac => passageChoices(p, frac, true).text?.quote ?? null)];
    })()""")
    assert result == [3002, "CDEFGHIJ klmnopqr", None]


# A page whose first line sets a 2 over an i between two stretches of text, as PDF.js gives it: the line ends after the 2.
# Each letter is 5 wide, those of the formula 3, and the text starts at 10; the 2 and the i both start at 35.
STACKED = """
  const script = (str, x, y, eol) => ({...run(str, x, y, eol), transform: [6, 0, 0, 6, x, y], width: 3 * str.length});
  const p = page(run('ABCDE', 10, 82, false), script('2', 35, 86, true), script('i', 35, 79, false),
                 run('FGHIJKL', 38, 82), run('mnopqrst', 10, 70));
"""


def test_a_drag_over_a_formula_with_two_scripts_takes_the_whole_line(passage):
    """A line that PDF.js ended between a superscript and the subscript under it is one line to a drag: from a letter
    before the formula to one behind it or in the next line, both scripts are in the quote, with a space between them as
    in the text the search reads. So are they from the next line back, and a press on the paragraph takes all of it."""
    result = passage(
        """(() => {"""
        + STACKED
        + """
      const quote = (...frac) => passageChoices(p, frac, true).text?.quote ?? null;
      const pressed = [.15, .28].map(y => paragraphStroke(p, .2, y)).map(({frac, downhill}) => passageText(p, frac, downhill).quote);
      return [quote(.17, .15, .38, 0), quote(.17, .15, .11, .12), passageChoices(p, [.17, .15, .38, .12], false).text?.quote,
        ...pressed];
    })()"""
    )
    paragraph = "ABCDE2 iFGHIJKL mnopqrst"
    assert result == ["BCDE2 iFGHI", "BCDE2 iFGHIJKL mnop", "IJKL mn", paragraph, paragraph]


def test_a_drag_may_start_or_end_at_either_of_two_stacked_scripts(passage):
    """The letter nearest to the pointer is the one a drag starts or ends at, above the line's middle the superscript and
    below it the subscript, though both stand at the same place along the line."""
    result = passage(
        """(() => {"""
        + STACKED
        + """
      const up = [.365, .11], low = [.365, .2];
      const quote = ([x, y], [toX, toY]) =>
        passageChoices(p, [Math.min(x, toX), Math.min(y, toY), Math.abs(toX - x), Math.abs(toY - y)], x <= toX === y <= toY).text?.quote;
      return [quote(up, [.47, .15]), quote(low, [.47, .2])];
    })()"""
    )
    assert result == ["2 iFG", "iFG"]


def test_a_rectangle_over_a_stacked_formula_takes_the_letters_inside_it(passage):
    """The letters inside a rectangle are read in the order of the line: over the formula and the letters around it, over
    those behind it alone, and over the upper script alone where the rectangle ends above the lower one."""
    result = passage(
        """(() => {"""
        + STACKED
        + """
      const inside = (...frac) => passageChoices(p, frac, true).inside?.quote ?? null;
      return [inside(.26, .05, .17, .17), inside(.39, .05, .09, .17), inside(.34, .05, .05, .075)];
    })()"""
    )
    assert result == ["DE2 iF", "FG", "2"]


def test_a_press_on_a_paragraph_that_starts_and_ends_with_a_fraction_takes_it_alone(passage):
    """A numerator at a paragraph's start reaches into the line over it, and a denominator at its end into the one under
    it. A press takes the paragraph from the one to the other, and nothing of its neighbours."""
    result = passage("""(() => {
      const fraction = (x, y, eol) => [run('2', x, y + 6.8), run('b', x, y - 6.8, eol)];
      const p = page(run('ABCDEFGHIJ', 10, 95), run('klm', 10, 83),
                     ...fraction(10, 68, false), run('NOPQRSTUV', 15, 68), run('wxyz', 10, 54, false), ...fraction(30, 54, true),
                     run('AB CDEFGHI', 10, 40), run('klm', 10, 28));
      return [[.3, .29], [.2, .44]].map(([x, y]) => paragraphStroke(p, x, y))
        .map(stroke => stroke && passageText(p, stroke.frac, stroke.downhill).quote);
    })()""")
    assert result == ["2 bNOPQRSTUV wxyz2 b"] * 2


def test_a_drag_goes_from_paragraph_to_paragraph_over_lines_with_tall_formulas(passage):
    """The pitch of a paragraph's lines and the size of their text tell where the next paragraph goes on. It does after a
    line whose formula reaches further up than down, whether the formula is behind the text or starts the line, and after
    one whose scripts are more letters than its text, for that has the text's size."""
    result = passage("""(() => {
      const script = (str, x, y, eol) => ({...run(str, x, y, eol), transform: [7, 0, 0, 7, x, y], width: 3.5 * str.length});
      const quote = (...items) => {
        const p = page(run('ABCDEFGHIJ', 10, 82), ...items, run('NOPQRS', 25, 54));
        return passageChoices(p, [.12, .14, .3, .28], true).text?.quote ?? null;
      };
      return [
        quote(run('kl', 10, 68, false), script('2', 20, 75.5, true), script('i', 20, 66, false), run('m', 23.5, 68)),
        quote(script('2', 10, 75.5, true), script('i', 10, 66, false), run('klm', 13.5, 68)),
        quote(run('kl', 10, 68, false), script('abcd', 20, 71.5, true), script('efgh', 20, 65, false), run('m', 34, 68)),
      ];
    })()""")
    assert result == ["ABCDEFGHIJ kl2 im NOPQ", "ABCDEFGHIJ 2 iklm NOPQ", "ABCDEFGHIJ klabcd efghm NOPQ"]


def test_a_link_over_one_of_two_stacked_numbers_has_that_number(passage):
    """A link may stand on a numerator alone, or on a denominator: its name and the reference it makes are read from that
    part of the line, not from both, nor from none for the line's middle is elsewhere. One over the text beside it has
    that. It is so in a fraction set close and in one set wide."""
    result = passage(
        """(() => {
      const part = (str, y, eol) => ({...run(str, 35, y, eol), transform: [6, 0, 0, 6, 35, y], width: 6});
      const read = (over, under, overTop, underTop) => {
        const p = page(run('ABCDE', 10, 82, false), part('25', over, true), part('36', under, false), run('FGHIJKL', 41, 82));
        const areas = [[.35, overTop, .06, .065], [.35, underTop, .06, .065], [.41, .1, .15, .1]];
        const flow = ({from, to}) => p.flow.t.slice(from, to);
        return [p.lines.length, wordsIn(p, areas), areas.map(area => flow(flowUnder(p, area)))];
      };
      return [read(86, 79, .085, .16), read(88, 76, .065, .19)];
    })()"""
    )
    assert result == [[1, ["25", "36", "FGH"], ["25", "36", "fgh"]]] * 2


def test_a_link_is_read_on_a_line_of_formulas_without_end(passage):
    """A drawing may set thousands of small signs in one line, each of them a part of its own. The two readers of the words
    under a link look at each part a few times, not at all of them for every one."""
    result = passage("""(() => {
      const sign = (str, x, size) => ({...run(str, x, 82), transform: [size, 0, 0, size, x, 82], width: .01});
      const count = 4000;
      const p = page(...Array.from({length: count}, (_, i) => sign('a', 10 + .01 * i, 6)), sign('T', 10 + .01 * count, 10));
      let reads = 0;
      const parts = p.lines[0].parts;
      p.lines[0].parts = new Proxy(parts, {get: (all, key) => { reads++; return Reflect.get(all, key); }});
      const spent = read => { reads = 0; read(); return reads < 100 * count; };
      const area = [.1, .1, .5, .1];
      return [p.lines.length, parts.length, spent(() => wordsIn(p, [area])), spent(() => flowUnder(p, area))];
    })()""")
    assert result == [1, 4001, True, True]


def test_a_page_is_read_for_drags_up_to_its_limit_and_for_the_search_beyond_it(passage):
    """A page of 8192 text items or 65536 letters is read for a drag, and one item or letter more is refused before its
    lines are built. The search reads every page, whatever its size."""
    result = passage("""(() => {
      const labels = count => Array.from({length: count}, (_, i) => run('7', 10 + (i % 90) * 8, 9 * Math.floor(i / 90)));
      const holding = items => ({getPage: async () => ({
        getTextContent: async () => ({items, styles: {}}),
        getViewport: () => ({transform: [1, 0, 0, -1, 0, 100], width: 100, height: 100}),
      })});
      const read = (items, bounded) => readTextPage(holding(items), 1, bounded)
        .then(page => page.lines.length, error => error.name);
      const long = count => [run('a'.repeat(count), 10, 82)];
      return Promise.all([read(labels(8192), true), read(labels(8193), true), read(labels(8193), false),
        read(long(65536), true), read(long(65537), true), read(long(65537), false)]);
    })()""")
    assert result == [8192, "RangeError", 8193, 1, "RangeError", 1]


def test_the_number_under_an_equation_with_a_fraction_is_that_equations(passage):
    """The rules for captions and equation numbers take a printed line put together from several as the rows PDF.js gives:
    an equation with a fraction that reaches over its number, which then stands under it, is still the equation beside
    that number, and "Eq. (3)" in the text a reference to it. So it is in a line that holds a fraction of its own before
    the name, whose box lies on the name; and a Roman number there is one by its capitals, which are read at their place
    in the line. A line that ends with an equation's number names another equation before its fraction."""
    rules = Path(__file__).resolve().parents[1] / "js" / "pdf"
    caption, mention = (json.dumps((rules / name).as_uri()) for name in ("rules-caption.ts", "rules-mention.ts"))
    result = passage(
        "Promise.all([import("
        + caption
        + "), import("
        + mention
        + """)]).then(([{targetsOn}, {mentionsIn}]) => {
      Object.assign(globalThis, {targetsOn, mentionsIn});
      const text = y => run('the keepers read the gauge of the harbour twice a day and wr', 10, y);
      const fraction = (x, y) => [run('a', x, y + 6.8), run('b', x, y - 6.8, false)];
      const p = {...page(text(280), text(268), text(256), run('x = ', 60, 230, false), ...fraction(80, 230),
        run(' + y + z + w + x + y + z + w + x + y + z', 85, 230), run('(3)', 295, 212),
        run('which at ', 10, 190, false), ...fraction(55, 190), run(' is in Eq. (3) and Table II', 60, 190), text(176),
        run('by Eq. (3) y = ', 10, 140, false), ...fraction(85, 140),
        run(' + l + m'.repeat(5) + ' (4)', 90, 140)),
        vt: [1, 0, 0, -1, 0, 300], w: 320, h: 300};
      const {targets, mentions} = pageReferences(p, 1);
      return [p.lines.length, targets.map(({kind, label}) => [kind, label]),
        mentions.map(({kind, labels, box}) => [kind, labels, box.map((side, k) => Math.round(side * [320, 300][k % 2]))])];
    })"""
    )
    named = [["equation", ["3"], [95, 102, 35, 10]], ["table", ["ii"], [155, 102, 40, 10]]]
    assert result == [8, [["equation", "3"], ["equation", "4"]], [*named, ["equation", ["3"], [25, 152, 35, 10]]]]
