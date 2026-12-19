"""The side pane's pure decisions (docs/handbook/viewer.md §나란히 보기), run from the served script under node.

Where the two panes stand for a document area's width, the document the side pane opens with, the reading spot at its
top, its share of the area, and the address that names both documents.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_split_rules.py
"""

import json

import pytest

from helpers import extract_js_fn, js_const, run_node


def node(names, expr, consts=()):
    """Runs expr (a JSON-able expression) under node with the served functions names and constants consts, and returns
    its value."""
    js = "\n".join(
        [*(js_const(c) for c in consts), *(extract_js_fn(n) for n in names), "console.log(JSON.stringify(%s));" % expr]
    )
    out = run_node(js)
    if out is None:
        pytest.skip("node is not installed")
    return json.loads(out)


def test_side_by_side_from_720px():
    """720px and wider stand side by side; under it one under the other."""
    expr = "[standsSideBySide(719), standsSideBySide(720), standsSideBySide(1600)]"
    assert node(["standsSideBySide"], expr, ["SPLIT_ROW_MIN"]) == [False, True, True]


def test_the_first_side_document():
    """The remembered document while it is one and not the main one; else the one after the main, round to the first;
    none for one document."""
    cases = [
        (["ms", "en", "fig"], "ms", None, "en"),
        (["ms", "en", "fig"], "fig", None, "ms"),
        (["ms", "en", "fig"], "ms", "fig", "fig"),
        (["ms", "en"], "ms", "gone", "en"),
        (["ms", "en"], "en", "en", "ms"),
        (["ms", "en"], None, None, "ms"),
        (["ms"], "ms", None, None),
    ]
    expr = "[%s]" % ",".join("firstSideDoc(%s)" % ",".join(json.dumps(v) for v in c[:3]) for c in cases)
    assert node(["firstSideDoc"], expr) == [c[3] for c in cases]


def test_first_side_doc_prefers_the_linked_partner():
    """The main document's linked translation partner first, before the remembered document and the next one; a partner
    that is the main document itself or no document of the instance leaves the rule as it is."""
    cases = [
        (["ms", "en", "nt"], "ms", "nt", "en", "en"),
        (["ms", "en", "nt"], "en", "nt", "ms", "ms"),
        (["nt", "ms", "en"], "en", None, "ms", "ms"),
        (["ms", "en", "nt"], "ms", "nt", "ms", "nt"),
        (["ms", "en", "nt"], "nt", None, "gone", "ms"),
        (["ms", "en", "nt"], "nt", "en", None, "en"),
        (["ms"], "ms", None, "en", None),
    ]
    expr = "[%s]" % ",".join("firstSideDoc(%s)" % ",".join(json.dumps(v) for v in c[:4]) for c in cases)
    assert node(["firstSideDoc"], expr) == [c[4] for c in cases]


def test_the_spot_at_the_top():
    """The first page whose bottom is past the top, and how far into it the top is; page 1 at 0 with no pages."""
    expr = (
        "[sideTopSpot([0,1000],[990,990],1495), sideTopSpot([0,1000],[990,990],0), sideTopSpot([0,1000],[990,990],995),"
        " sideTopSpot([],[],300)]"
    )
    assert node(["sideTopSpot"], expr) == [
        {"page": 2, "frac": 0.5},
        {"page": 1, "frac": 0},
        {"page": 2, "frac": 0},
        {"page": 1, "frac": 0},
    ]


def test_the_share_is_held_within_bounds():
    """A quarter to three quarters; half for a value that is not a number."""
    expr = "[splitShare(0.1), splitShare(0.9), splitShare(0.4), splitShare(NaN), splitShare('0.4'), splitShare(null)]"
    assert node(["splitShare"], expr, ["SPLIT_SHARE"]) == [0.25, 0.75, 0.4, 0.5, 0.5, 0.5]


def test_the_address_names_both_documents():
    """#doc=<main>, with &side=<side> while the side pane shows one."""
    expr = "[docHash('ms', null), docHash('ms', 'en'), docHash('en', 'en')]"
    assert node(["docHash"], expr) == ["#doc=ms", "#doc=ms&side=en", "#doc=en&side=en"]
