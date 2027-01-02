"""A drag takes the letters its two ends stand on, by where the PDF draws them (js/pdf/rules-glyphs.ts).

A text item gives only its whole width, so the wider space after a sentence, a justified line's words and tracked letters
used to be placed by a generic font's widths, and a drag over one sentence took a letter of the next. These tests give
the reader the operator lists of lines whose letter positions are known; DraggedLetters in test_viewer_search.py drags
over real PDFs."""

import json
import random
from pathlib import Path

import pytest

import helpers_js
from helpers import run_node

JS = Path(__file__).resolve().parents[1] / "js"
# Sets one line as a TeX PDF does: strings are glyph runs, numbers the adjustments between them in thousandths of an em
# (a positive one tightens). `starts` are the true positions, one per character of the item's text and the line's end.
TYPESET = r"""
    const OPS = {};
    ['save','restore','transform','beginText','endText','setFont','setTextMatrix','moveText','nextLine','setLeading',
     'setLeadingMoveText','setCharSpacing','setWordSpacing','setHScale','setTextRise','setGState','showText',
     'paintFormXObjectBegin','paintFormXObjectEnd','beginGroup','endGroup'].forEach((name, i) => { OPS[name] = i + 1; });
    const WIDTHS = {i: 278, l: 222, '.': 278, m: 833, W: 944, t: 278, r: 333, '\uFB01': 500};
    const widthOf = letter => WIDTHS[letter] ?? (letter >= '\uAC00' ? 1000 : 556);
    function line(parts, {x = 40, y = 300, size = 10, tracking = 0, unit = 0.001, font = 'F'} = {}) {
      const starts = [], glyphs = [];
      let str = '', at = 0, end = 0;
      for (const part of parts) {
        if (typeof part === 'number') {
          glyphs.push(part);
          if (part <= -150) { str += ' '; starts.push(end); }
          at -= part / 1000 * size;
          continue;
        }
        for (const letter of part) {
          glyphs.push({unicode: letter, width: widthOf(letter) * 0.001 / unit, isSpace: false});
          starts.push(at); str += letter;
          end = at + widthOf(letter) / 1000 * size;
          at = end + tracking;
        }
      }
      starts.push(end);
      return {starts, item: {str, width: end, height: size, hasEOL: true, fontName: font, transform: [size, 0, 0, size, x, y]},
              list: [['beginText', []], ['setFont', [font, size]], ['setCharSpacing', [tracking]],
                     ['setTextMatrix', [[1, 0, 0, 1, x, y]]], ['showText', [glyphs]], ['endText', null]]};
    }
    function operators(...lists) {
      const all = lists.flat();
      return {fnArray: all.map(([name]) => OPS[name]), argsArray: all.map(([, args]) => args)};
    }
    const spots = (list, unit = 0.001) => drawnGlyphs(list, OPS, () => unit);
    function measured(...lines) {
      const items = lines.map(one => one.item), found = searchLines(items);
      return {items, lines: found, flow: searchFlow(found), vt: [1, 0, 0, -1, 0, 400], w: 400, h: 400, styles: {},
              edges: textEdges(items, spots(operators(...lines.map(one => one.list))))};
    }
    // A drag from the middle of character `from` of a line to the middle of character `to`, both by their true places.
    function drag(one, from, to, page = measured(one)) {
      const middle = i => (one.item.transform[4] + (one.starts[i] + one.starts[i + 1]) / 2) / 400;
      const [left, right] = [middle(from), middle(to)].sort((a, b) => a - b);
      const y = (400 - one.item.transform[5] - 3) / 400;
      return passageChoices(page, [left, y, right - left, 0], from <= to).text?.quote ?? null;
    }
"""


@pytest.fixture(scope="module")
def glyphs():
    """Runs an expression over the viewer's glyph reader, line layout and drag geometry. The estimate it replaces is a
    font whose letters are all one width."""
    flow, selection, fold, rules = helpers_js.module_texts(
        [JS / "pdf/flow.ts", JS / "pdf/view-passage.ts", JS / "platform/text-fold.ts", JS / "pdf/rules-glyphs.ts"]
    )
    wanted = (
        (
            flow,
            (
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
            ),
        ),
        (selection, ("PARAGRAPH_INDENT", "PITCH_JOIN", "PITCH_MAX", "passagePages", "widestPitches")),
        (rules, ("IDENTITY", "SAME_SPOT", "SAME_END")),
    )
    source = [helpers_js.module_declaration(module, name) for module, names in wanted for name in names]
    for module in (flow, selection, fold, rules):
        source.extend(
            module[fn.start : fn.end] for fn in helpers_js.top_level_functions(module) if fn.name != "searchMeasure"
        )
    source.append("function searchMeasure(text) { return Array.from(text).length; }")
    script = "\n".join(source) + TYPESET

    def evaluate(expression):
        """The expression's value, through JSON."""
        return json.loads(run_node(script + "\nconsole.log(JSON.stringify(" + expression + "));"))

    return evaluate


def test_a_drag_over_one_sentence_takes_only_its_letters(glyphs):
    """The space after a sentence is wider than the line's others. The drag from the second sentence's first letter to
    its period quotes that sentence, forward and backward, where the width estimate takes a neighbour's letter."""
    result = glyphs("""(() => {
      const one = line(['Still', -260, 'ill.', -900, 'We', -240, 'will', -240, 'fill', -240, 'it.', -900, 'Two', -260,
                        'more.']);
      const text = one.item.str, from = text.indexOf('We'), to = text.indexOf('it.') + 2;
      const estimated = {...measured(one), edges: undefined};
      return [text, drag(one, from, to), drag(one, to, from), drag(one, from, to, estimated)];
    })()""")
    text, forward, backward, estimated = result
    assert text == "Still ill. We will fill it. Two more."
    assert forward == backward == "We will fill it."
    assert estimated != "We will fill it."


def test_every_word_of_a_line_is_quoted_whole_and_alone(glyphs):
    """One word dragged from its first letter to its last is the quote, in a justified line, a tracked one, Hangul with
    Latin, and one with a ligature, which PDF.js writes as one glyph and either one letter or two."""
    result = glyphs(r"""[
      line(['Willow', -480, 'trims', -500, 'mild', -470, 'light.']),
      line(['Willow', -480, 'trims', -500, 'mild'], {tracking: 1.5}),
      line(['한글', -300, '문장이', -330, 'mix', 20, '된다.', -700, '다음', -300, '글이다.']),
      line(['the', -300, '\uFB01', 'll', -350, 'is', -900, 'mild.']),
      (() => { const one = line(['the', -300, '\uFB01', 'll', -350, 'is', -900, 'mild.']);
        const at = one.item.str.indexOf('\uFB01'), half = (one.starts[at] + one.starts[at + 1]) / 2;
        one.item.str = one.item.str.replace('\uFB01', 'fi'); one.starts.splice(at + 1, 0, half); return one; })(),
    ].map(one => {
      const words = [...one.item.str.matchAll(/\S+/g)];
      return [words.map(word => word[0]), words.map(word => drag(one, word.index, word.index + word[0].length - 1))];
    })""")
    assert [len(words) for words, _ in result] == [4, 3, 5, 4, 4]
    for words, quotes in result:
        assert quotes == words


def test_edges_equal_the_drawn_positions_for_any_line(glyphs):
    """Property: for random runs, kerns, sizes, tracking and places, over several items on one page with other drawing
    between them, each item has one edge per character and its end, they never go back, and each is where the line was
    set."""
    rng = random.Random(20)
    pages = []
    for _ in range(120):
        lines = []
        for index in range(rng.randint(1, 4)):
            parts = []
            for _ in range(rng.randint(1, 6)):
                parts.append("".join(rng.choice("ilmWtre.한글\ufb01") for _ in range(rng.randint(1, 7))))
                parts.append(rng.choice((-900, -333, -250, -40, 15, 60)))
            options = {
                "x": rng.uniform(0, 300),
                "y": 380 - 30 * index,
                "size": rng.choice((6, 9.96, 12)),
                "tracking": rng.choice((0, 0, 0.7, 2)),
            }
            lines.append([parts[:-1], options])
        pages.append(lines)
    result = glyphs(
        """%s.map(lines => {
      const made = lines.map(([parts, options]) => line(parts, options));
      const noise = [['save', []], ['transform', [2, 0, 0, 3, 7, 9]], ['setTextMatrix', [[0, 1, -1, 0, 3, 4]]],
                     ['restore', []]];
      const edges = textEdges(made.map(one => one.item), spots(operators(...made.flatMap(one => [noise, one.list]))));
      return made.map((one, i) => [one.item.str, one.starts, edges[i]]);
    })"""
        % json.dumps(pages)
    )
    for text, starts, edges in (line for page in result for line in page):
        assert edges is not None, text
        assert len(edges) == len(text) + 1
        assert all(edges[i] <= edges[i + 1] for i in range(len(text))), text
        assert edges == pytest.approx(starts, abs=1e-6), text


def test_glyphs_are_followed_through_the_page_and_form_matrices(glyphs):
    """A scaled page, a form drawn inside it, a stretched run set upward, a Type 3 font's own width unit, and the
    operators that move to a next line all place the letters where the text item says the line is."""
    upward, below, (type3, starts) = glyphs("""(() => {
      const glyph = (unicode, width) => ({unicode, width, isSpace: false});
      const scaled = [['save', []], ['transform', [2, 0, 0, 2, 10, 20]],
        ['paintFormXObjectBegin', [[1, 0, 0, 1, 5, 5], null]],
        ['beginText', []], ['setFont', ['F', 5]], ['setHScale', [50]], ['setTextMatrix', [[0, 1, -1, 0, 30, 40]]],
        ['showText', [[glyph('a', 500), -1000, glyph('b', 400)]]], ['paintFormXObjectEnd', []], ['restore', []]];
      const upward = {str: 'a b', width: 9.5, transform: [0, 10, -10, 0, 80, 110]};
      const next = [['beginText', []], ['setFont', ['F', 10]], ['setLeading', [12]], ['moveText', [50, 200]],
        ['showText', [[glyph('c', 600)]]], ['nextLine', []], ['showText', [[glyph('d', 700)]]]];
      const below = [{str: 'c', width: 6, transform: [10, 0, 0, 10, 50, 200]},
                     {str: 'd', width: 7, transform: [10, 0, 0, 10, 50, 188]}];
      const type3 = line(['ab', -400, 'c'], {unit: 0.01});
      return [textEdges([upward], spots(operators(scaled))), textEdges(below, spots(operators(next))),
              [textEdges([type3.item], spots(operators(type3.list), 0.01))[0], type3.starts]];
    })()""")
    assert upward == [pytest.approx([0, 2.5, 7.5, 9.5])]
    assert below == [pytest.approx([0, 6]), pytest.approx([0, 7])]
    assert type3 == pytest.approx(starts)


def test_an_item_its_glyphs_do_not_match_keeps_the_estimate(glyphs):
    """Text drawn differently from how it reads, a wrong width, right-to-left and blank items have no edges, and the item
    after them is still measured. Malformed operators are passed over."""
    result = glyphs("""(() => {
      const good = line(['mild', -300, 'light'], {y: 200});
      const other = change => { const one = line(['trim'], {y: 300}); Object.assign(one.item, change); return one; };
      const cases = [{str: 'tram'}, {width: 40}, {dir: 'rtl'}, {str: ' '}, {transform: [0, 0, 0, 0, 0, 0]}].map(other);
      const broken = [['setFont', [null, 'x']], ['setTextMatrix', []], ['transform', ['a']], ['showText', [null]],
                      ['showText', [[null, {}, 'x', {unicode: 3, width: 4}]]], ['restore', []], ['moveText', null]];
      return cases.map(one => textEdges([one.item, good.item], spots(operators(broken, one.list, good.list))))
        .map(([bad, fine]) => [bad, fine !== null]);
    })()""")
    assert result == [[None, True]] * 5
