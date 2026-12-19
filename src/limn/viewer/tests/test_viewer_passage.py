"""PDF drags can follow text between two letters or collect only letters inside the dragged rectangle."""

import json
from pathlib import Path

import pytest

import helpers_js
from helpers import run_node


@pytest.fixture(scope="module")
def passage():
    """Exercise the viewer's actual line layout and cluster geometry with a fixed-width, five-point font advance."""
    pdf = Path(__file__).resolve().parents[1] / "js" / "pdf"
    flow, selection = helpers_js.module_texts([pdf / "flow.ts", pdf / "view-passage.ts"])
    constants = ("SEARCH_BREAK", "SEARCH_CJK", "SEARCH_EDGE_POINTS", "SEARCH_GUTTER")
    source = [helpers_js.module_declaration(flow, name) for name in constants]
    source.append(helpers_js.module_declaration(selection, "passagePages"))
    for module in (flow, selection):
        source.extend(
            module[fn.start : fn.end] for fn in helpers_js.top_level_functions(module) if fn.name != "searchMeasure"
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
        return json.loads(run_node(script + "\nconsole.log(JSON.stringify(" + expression + "));"))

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
