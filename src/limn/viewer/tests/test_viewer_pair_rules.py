"""The translation pair's pure rules (documents/rules-pair.ts), run from the served script under node.

Whether a pair-place answer may still move the view, the note an arrival shows, the lag list's words, the link
switch's tip, whether the lag section shows, and the key a point's answer is remembered by. The facts and answers are
built from the spec's JSON (docs/superpowers/specs/2026-12-18-translation-pair-documents-design.md §4, §8).

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_pair_rules.py
"""

import json
import re
import unittest

import pytest

from helpers import UI_EN, VIEWER, extract_js_fn, js_const, js_i18n, run_node

# The pair modules whose Korean strings reach the screen: the rules' notes and words, the requests' `what`.
PAIR_MODULES = [VIEWER / "js" / "documents" / name for name in ("rules-pair.ts", "api-pair.ts")]
HANGUL = re.compile(r"[가-힣]")
FACTS = {
    "doc": "en",
    "role": "source",
    "linked": True,
    "at": "2026-12-18 14:02:11",
    "by": {"login": "alice@example.com", "name": "Alice Kim"},
    "lag_state": "ready",
    "lag_n": 3,
    "pair_rev": "1f3a9c0d2b47",
}
SIDE = {"ranges": [{"file": "en/main.tex", "lo": 41, "hi": 44}], "page": 3, "y": 0.42, "pdf_build": "pages"}
BLOCK = {"pair": "en", "linked": True, "level": "block", "how": "label", "from": SIDE, "to": SIDE}
ASKED = {"seq": 4, "navigation": 7, "touches": 2, "build": "pages", "linked": True}
# Each lookup table rules-pair.ts reads its words from, for a harness that pulls a function reading one.
TABLES = (
    "PAIR_TIMING",
    "SAME_TOP",
    "PLACE_NONE_NOTE",
    "ARRIVAL_ERROR_NOTE",
    "DEPARTURE_ERROR_NOTE",
    "LEVEL_NOTE",
    "LAG_WHY_TEXT",
    "LAG_ERROR_TEXT",
    "LAG_LEVEL_TEXT",
)
# rules-pair-head.ts's tables and functions: what lagTitle reads a head's words with.
HEAD_TABLES = (
    "REFERENCE_COMMANDS",
    "EQUATION_REFERENCE",
    "CITATION_COMMAND",
    "DROPPED_COMMANDS",
    "SECOND_KEPT_COMMANDS",
    "OPTION_COMMANDS",
    "PRINTED_COMMANDS",
    "ESCAPED_SYMBOLS",
    "SPACING_SYMBOLS",
)
HEAD_FUNCTIONS = ["readableHead", "headWords", "headGroupEnd", "headOptionsEnd", "headSkipSpace", "headArguments"]


def node(names, expr, lang="ko"):
    """Runs expr (a JSON-able expression) under node with the served functions names, rules-pair.ts's and
    rules-pair-head.ts's tables and the message functions in lang, and returns its value."""
    js = "\n".join(
        [
            js_i18n(lang),
            *(js_const(t) for t in TABLES + HEAD_TABLES),
            *(extract_js_fn(n) for n in names),
            "console.log(JSON.stringify(%s));" % expr,
        ]
    )
    out = run_node(js)
    if out is None:
        pytest.skip("node is not installed")
    return json.loads(out)


def holds(asked, now, answer, elapsed, rule="landingHolds"):
    """rule(asked, now, answer, elapsed) under node - landingHolds, or stayHolds -, with the visitHolds both call."""
    args = ",".join(json.dumps(v) for v in (asked, now, answer, elapsed))
    return node(["visitHolds", rule], "%s(%s)" % (rule, args))


def test_landing_holds_only_inside_the_window():
    """An answer that came within 250 ms may move the view; one at 251 ms may not."""
    assert holds(ASKED, ASKED, BLOCK, 250) is True
    assert holds(ASKED, ASKED, BLOCK, 251) is False


def test_landing_fails_on_any_moved_visit():
    """Another switch, another navigation or another pair touch since the request each drop the answer."""
    for field in ("seq", "navigation", "touches"):
        assert holds(ASKED, {**ASKED, field: ASKED[field] + 1}, BLOCK, 10) is False, field


def test_landing_fails_on_another_build():
    """A rebuild between the request and the answer: to.pdf_build is not the build on screen now."""
    assert holds(ASKED, {**ASKED, "build": "pages-20261218093000"}, BLOCK, 10) is False


def test_landing_fails_when_unlinked_or_none():
    """The link switched off since the request, an answer with no place, or an arriving side with no page."""
    none = {"pair": "en", "linked": False, "level": "none", "reason": "unlinked"}
    no_page = {**BLOCK, "to": {"ranges": SIDE["ranges"], "place_error": "not_in_build"}}
    assert holds(ASKED, {**ASKED, "linked": False}, BLOCK, 10) is False
    assert holds(ASKED, ASKED, none, 10) is False
    assert holds(ASKED, ASKED, no_page, 10) is False


def test_stay_holds_for_an_answer_with_no_place_inside_its_visit():
    """An answer of level none or with no page on the arriving side is said within 250 ms in the visit it was asked in,
    whatever build is on screen; not at 251 ms, not in another switch, navigation or after a pair touch, and never for
    an answer that gives a place."""
    none = {"pair": "en", "linked": True, "level": "none", "reason": "no_text_here"}
    no_page = {**BLOCK, "to": {"ranges": SIDE["ranges"], "place_error": "no_build"}}
    elsewhere = {**ASKED, "build": "pages-20261218093000"}
    assert holds(ASKED, elsewhere, none, 250, "stayHolds") is True
    assert holds(ASKED, ASKED, no_page, 10, "stayHolds") is True
    assert holds(ASKED, ASKED, none, 251, "stayHolds") is False
    for field in ("seq", "navigation", "touches"):
        assert holds(ASKED, {**ASKED, field: ASKED[field] + 1}, none, 10, "stayHolds") is False, field
    assert holds(ASKED, ASKED, BLOCK, 10, "stayHolds") is False


# A float the build carried to page 3: its first line's record stays on page 2 (where spec §4 measures page and y),
# and every box of its one range is on page 3.
FLOAT = {**SIDE, "page": 2, "y": 0.0, "boxes": [{"page": 3, "frac": [0.1, 0.3, 0.8, 0.2]}]}


def test_place_on_page_is_the_first_line_unless_its_one_range_prints_on_another_page():
    """page and y as the side gives them - with no box, with a box on that page (even one above the first line: a range
    running into the next column), or with more than one range (a later range's box on another page, the first range
    too long to mark giving none) -; the first box's page and top when the side is one range none of whose boxes is on
    that page (a float carried to a later page); none for a side with no page."""
    above = {**SIDE, "boxes": [{"page": 3, "frac": [0.55, 0.08, 0.4, 0.1]}, {"page": 3, "frac": [0.1, 0.42, 0.4, 0.5]}]}
    later = {**FLOAT, "ranges": [*SIDE["ranges"], {"file": "en/main.tex", "lo": 60, "hi": 60}]}
    sides = [SIDE, above, FLOAT, later, {"ranges": SIDE["ranges"], "place_error": "not_in_build"}, None]
    expr = "[%s]" % ",".join("placeOnPage(%s)" % ("undefined" if side is None else json.dumps(side)) for side in sides)
    assert node(["placeOnPage"], expr) == [
        {"page": 3, "y": 0.42},
        {"page": 3, "y": 0.42},
        {"page": 3, "y": 0.3},
        {"page": 2, "y": 0.0},
        None,
        None,
    ]


def test_arrival_depth_keeps_the_leaving_block_s_height():
    """The arriving place stands as far from the reading point's depth as the leaving block's first line stood from the
    point - when that line was measured on the point's page and build; otherwise, or with no page for it, at the point's
    own depth."""
    point = {"page": 3, "y": 0.5, "depth": 256, "pageHeight": 1000}
    sides = [
        SIDE,
        {**SIDE, "page": 4},
        {**SIDE, "pdf_build": "pages-20261218093000"},
        {"ranges": SIDE["ranges"], "place_error": "not_in_build"},
        None,
    ]
    expr = "[%s]" % ",".join(
        "arrivalDepth(%s,'pages',%s)" % (json.dumps(point), "undefined" if side is None else json.dumps(side))
        for side in sides
    )
    assert node(["placeOnPage", "arrivalDepth"], expr) == [pytest.approx(176), 256, 256, 256, 256]


def test_arrival_depth_from_a_float_is_its_box_s_height():
    """A leaving float carried to the point's page stands where its first box does: 0.3 down page 3 from the point at
    0.5 of a 1000px page is 200px above the point's depth."""
    point = {"page": 3, "y": 0.5, "depth": 256, "pageHeight": 1000}
    expr = "arrivalDepth(%s,'pages',%s)" % (json.dumps(point), json.dumps(FLOAT))
    assert node(["placeOnPage", "arrivalDepth"], expr) == pytest.approx(56)


def test_place_height_is_that_of_the_one_box_the_place_opens():
    """A side whose one box starts at its place is as tall as from the place to the box's foot, the two tops measured up
    to a hundredth of the page apart; a side of several boxes, one whose box starts elsewhere on the page (the first
    line stands inside it), one with no box and one with no page have no height."""
    figure = {**SIDE, "y": 0.3, "boxes": [{"page": 3, "frac": [0.1, 0.3, 0.8, 0.25]}]}
    near = {**figure, "y": 0.305}
    inside = {**figure, "y": 0.45}
    two = {**figure, "boxes": [*figure["boxes"], {"page": 4, "frac": [0.1, 0.1, 0.8, 0.1]}]}
    sides = [figure, near, FLOAT, inside, two, {**figure, "boxes": []}, {"ranges": [], "place_error": "no_build"}]
    expr = "[%s]" % ",".join("placeHeight(%s)" % json.dumps(side) for side in sides)
    assert node(["placeOnPage", "placeHeight"], expr) == pytest.approx([0.25, 0.245, 0.2, 0, 0, 0, 0])


def test_whole_depth_moves_a_place_no_farther_than_it_needs():
    """Between 40 and 800: a place that stands whole at its depth stays; one that would run past the foot is raised, one
    that would start above the top is lowered, just enough; one taller than the room, or of no known height, stays."""
    asked = [(256, 300), (600, 300), (-90, 300), (256, 760), (256, 761), (-90, 0)]
    expr = "[%s]" % ",".join("wholeDepth(%d,%d,40,800)" % each for each in asked)
    assert node(["wholeDepth"], expr) == [256, 500, 40, 40, 256, -90]


def test_arrival_note_per_level_and_reason():
    """A block needs no note; a group and a section name the level; each of the six reasons of level none and both
    place errors of the arriving side have their note (Task 0 Step 3 #3, #4, #8)."""
    reasons = {
        "unlinked": "연결이 꺼져 있어 기억한 자리로 왔습니다",
        "pdf_build_gone": "빌드가 바뀌어 짝 자리를 찾지 못했습니다",
        "no_text_here": "이 자리에서 본문 줄을 찾지 못했습니다",
        "no_source_here": "이 자리의 원고 줄을 찾지 못했습니다",
        "source_unreadable": "원고 파일을 읽지 못했습니다",
        "pair_too_large": "원고가 커서 짝을 맞추지 못했습니다",
    }
    errors = {
        "no_build": "짝 문서에 빌드가 없어 기억한 자리로 왔습니다",
        "not_in_build": "짝 자리가 빌드에 없어 기억한 자리로 왔습니다",
    }
    answers = [BLOCK, {**BLOCK, "level": "group"}, {**BLOCK, "level": "section", "how": "limit"}]
    answers += [{"pair": "en", "linked": r != "unlinked", "level": "none", "reason": r} for r in reasons]
    answers += [{**BLOCK, "to": {"ranges": SIDE["ranges"], "place_error": e}} for e in errors]
    expr = "[%s]" % ",".join("arrivalNote(%s)" % json.dumps(a) for a in answers)
    assert node(["arrivalNote"], expr) == [
        None,
        "짝 문단을 가리지 못해 구간 첫머리로 왔습니다",
        "짝 문단을 가리지 못해 절 첫머리로 왔습니다",
        *reasons.values(),
        *errors.values(),
    ]


def test_departure_note_per_place_error():
    """A list row that goes to its own side: a note for each place error of that side (from), none when it has a page."""
    answers = [BLOCK] + [
        {**BLOCK, "from": {"ranges": SIDE["ranges"], "place_error": e}} for e in ("no_build", "not_in_build")
    ]
    expr = "[%s]" % ",".join("departureNote(%s)" % json.dumps(a) for a in answers)
    assert node(["departureNote"], expr) == [
        None,
        "빌드가 없어 기억한 자리로 왔습니다",
        "그 자리가 빌드에 없어 기억한 자리로 왔습니다",
    ]


def test_departure_note_on_the_build_on_screen_and_for_no_place():
    """Given the build on screen: none when from was measured on it, the not-in-build note when on another build; an
    answer with no from says its level none reason, and one with neither says nothing."""
    cases = [
        (BLOCK, "pages"),
        (BLOCK, "pages-20261218093000"),
        ({"pair": "en", "linked": False, "level": "none", "reason": "unlinked"}, "pages"),
        ({"pair": "en", "linked": True, "level": "none", "reason": "pair_too_large"}, "pages"),
        ({"pair": "en", "linked": True, "level": "none"}, "pages"),
    ]
    expr = "[%s]" % ",".join("departureNote(%s,%s)" % (json.dumps(a), json.dumps(b)) for a, b in cases)
    assert node(["departureNote"], expr) == [
        None,
        "그 자리가 빌드에 없어 기억한 자리로 왔습니다",
        "연결이 꺼져 있어 기억한 자리로 왔습니다",
        "원고가 커서 짝을 맞추지 못했습니다",
        None,
    ]


def test_departure_place_only_on_the_build_on_screen():
    """The page, y and boxes of from when it was measured on the build on screen - a float's first box's page and top
    when no box is on its page -; none for another build, a place error, a side with no page or no from."""
    cases = [
        (BLOCK, "pages"),
        ({**BLOCK, "from": {k: v for k, v in SIDE.items() if k != "boxes"}}, "pages"),
        (BLOCK, "pages-20261218093000"),
        ({**BLOCK, "from": {"ranges": SIDE["ranges"], "place_error": "no_build"}}, "pages"),
        ({**BLOCK, "from": {"ranges": SIDE["ranges"]}}, "pages"),
        ({"pair": "en", "linked": True, "level": "none", "reason": "no_source_here"}, "pages"),
    ]
    boxed = {**BLOCK, "from": {**SIDE, "boxes": [{"page": 3, "frac": [0.1, 0.42, 0.8, 0.03]}]}}
    cases[0] = (boxed, "pages")
    cases.append(({**BLOCK, "from": FLOAT}, "pages"))
    expr = "[%s]" % ",".join("departurePlace(%s,%s)" % (json.dumps(a), json.dumps(b)) for a, b in cases)
    assert node(["placeOnPage", "departurePlace"], expr) == [
        {"page": 3, "y": 0.42, "boxes": [{"page": 3, "frac": [0.1, 0.42, 0.8, 0.03]}]},
        {"page": 3, "y": 0.42, "boxes": []},
        None,
        None,
        None,
        None,
        {"page": 3, "y": 0.3, "boxes": FLOAT["boxes"]},
    ]


def test_side_range():
    """A lag row's side is asked by its first range; with none, by the one line it stands after, else before; a side
    with none of these by nothing."""
    first = {"file": "en/main.tex", "lo": 41, "hi": 44}
    sides = [
        {"ranges": [first, {"file": "en/main.tex", "lo": 50, "hi": 52}]},
        {"ranges": [], "after": {"file": "en/main.tex", "line": 61}, "before": {"file": "en/main.tex", "line": 70}},
        {"ranges": [], "before": {"file": "en/main.tex", "line": 3}},
        {"ranges": []},
    ]
    expr = "[%s]" % ",".join("sideRange(%s)" % json.dumps(s) for s in sides)
    assert node(["sideRange"], expr) == [
        first,
        {"file": "en/main.tex", "lo": 61, "hi": 61},
        {"file": "en/main.tex", "lo": 3, "hi": 3},
        None,
    ]


def test_pair_roles_from_either_document():
    """The source and translation keys seen from the source document and from the translation document."""
    expr = "[pairRoles('ms',%s),pairRoles('en',%s)]" % (
        json.dumps({**FACTS, "doc": "en", "role": "source"}),
        json.dumps({**FACTS, "doc": "ms", "role": "translation"}),
    )
    assert node(["pairRoles"], expr) == [{"source": "ms", "translation": "en"}] * 2


def test_lag_of_pair_and_lag_current():
    """A list read for a document or its partner is the pair's list; it is current only at the pair's revision now. A
    list read for a third document, or none yet, is neither."""
    facts = {**FACTS, "doc": "en", "role": "source"}
    lists = [
        {"doc": "ms", "revision": FACTS["pair_rev"]},
        {"doc": "en", "revision": FACTS["pair_rev"]},
        {"doc": "en", "revision": "0000aaaa1111"},
        {"doc": "nt", "revision": FACTS["pair_rev"]},
        {"doc": "", "revision": ""},
    ]
    expr = "[%s]" % ",".join(
        "[lagOfPair(%s,'ms',%s),lagCurrent(%s,'ms',%s)]"
        % (json.dumps(item["doc"]), json.dumps(facts), json.dumps(item), json.dumps(facts))
        for item in lists
    )
    assert node(["lagOfPair", "lagCurrent"], expr) == [
        [True, True],
        [True, True],
        [True, False],
        [False, False],
        [False, False],
    ]


def test_lag_level_text():
    """A group row says 구간 and a section row 절 (§9 구간(절)); a block row says nothing."""
    expr = "[lagLevelText('group'),lagLevelText('section'),lagLevelText('block')]"
    assert node(["lagLevelText"], expr) == ["구간", "절", None]
    assert node(["lagLevelText"], expr, lang="en") == ["Passage", "Section", None]


def test_lag_title():
    """A row's title is the words of its source head; without a head, or with one of markup alone, where the source side
    stands by its file's name - its first range (one line or several), the line it stands after, or before -; none for
    a side with none of these."""
    sides = [
        {"ranges": [{"file": "kr/main.tex", "lo": 48, "hi": 48}], "head": "응답계수를 이용한 …"},
        {"ranges": [{"file": "kr/main.tex", "lo": 48, "hi": 48}], "head": "그림~\\ref{fig:pipeline} 은 30\\%"},
        {"ranges": [{"file": "kr/main.tex", "lo": 12, "hi": 12}], "head": "\\label{sec:intro}"},
        {"ranges": [{"file": "kr/main.tex", "lo": 48, "hi": 48}]},
        {"ranges": [{"file": "kr/main.tex", "lo": 88, "hi": 94}]},
        {"ranges": [], "after": {"file": "kr/main.tex", "line": 130}},
        {"ranges": [], "before": {"file": "main.tex", "line": 3}},
        {"ranges": []},
    ]
    expr = "[%s]" % ",".join("lagTitle(%s)" % json.dumps(s) for s in sides)
    names = ["lagTitle", *HEAD_FUNCTIONS]
    assert node(names, expr) == [
        "응답계수를 이용한 …",
        "그림 fig:pipeline 은 30%",
        "main.tex 12줄",
        "main.tex 48줄",
        "main.tex 88–94줄",
        "main.tex 130줄 뒤",
        "main.tex 3줄 앞",
        None,
    ]
    assert node(names, expr, lang="en")[5:7] == ["main.tex after line 130", "main.tex before line 3"]


# A lag row's head as it stands in the .tex file, and the words its title shows (rules-pair-head.ts readableHead).
READABLE_HEADS = [
    # Escaped characters as themselves, a tie as a space, a citation as its keys in brackets.
    (
        "건물 부문은 에너지 소비의 약 30\\%를 차지한다~\\citep{iea2023}. 이 가운데",
        "건물 부문은 에너지 소비의 약 30%를 차지한다 [iea2023]. 이 가운데",
    ),
    ("50\\,\\% and A\\&B \\#1 a\\_b \\{x\\}", "50 % and A&B #1 a_b {x}"),
    # A reference as its key; \eqref's in parentheses; a citation's options dropped, its keys trimmed.
    ("그림~\\ref{fig:pipeline} 은 전체 절차를", "그림 fig:pipeline 은 전체 절차를"),
    (
        "the loss in Eq.~\\eqref{eq:loss} \\citep[see][p.~3]{park2021, lee2022}",
        "the loss in Eq. (eq:loss) [park2021, lee2022]",
    ),
    ("\\Cref{fig:a,fig:b} and \\cite*{k}", "fig:a, fig:b and [k]"),
    # A command around words as its words; a command that prints nothing the paragraph is known by, dropped.
    ("\\section{Introduction}\\label{sec:intro} Buildings", "Introduction Buildings"),
    ("\\emph{adaptive} transfer --- a \\textbf{new} way -- here", "adaptive transfer — a new way – here"),
    # Only a command that takes optional arguments reads a bracket after it as one; after any other the bracket is
    # the paragraph's, closed or not.
    ("\\section [Short] {Long title} text", "Long title text"),
    ("\\item [a)] First", "First"),
    ("For $x \\in [0,1)$ the solution is unique.", "For x ∈ [0,1) the solution is unique."),
    ("$x\\in[0,1]$ holds", "x∈[0,1] holds"),
    ("\\noindent [0,1) is the domain", "[0,1) is the domain"),
    ("a\\\\[b, c and d", "a [b, c and d"),
    ("A\\\\[2pt][0,1) is half-open", "A [0,1) is half-open"),
    ("\\begin{itemize} \\item First \\includegraphics[width=3cm]{a.pdf}", "First"),
    ("see \\href{https://example.com/a}{the site}", "see the site"),
    # The words of a colour stay and its name goes, as an argument or as a declaration, with its model.
    ("the \\textcolor{red}{revised words} and \\textcolor[rgb]{1,0,0}{more} here", "the revised words and more here"),
    ("{\\color{blue}New text} on \\colorbox {yellow} {marked words}", "New text on marked words"),
    ("\\textcolor{red}{cut sho", "cut sho"),
    # White space between a command and its arguments is skipped, as TeX does (the head joins lines with spaces); the
    # space after a command with no argument stays.
    ("by \\citep [see] {a,b} next", "by [a, b] next"),
    ("\\label {fig:x} Text \\textbf {bold} x", "Text bold x"),
    ("(\\href {https://example.org} {site})", "(site)"),
    ("word \\relax next", "word next"),
    # A dropped command takes its one argument and the options right after it; a group after those is the paragraph's.
    ("\\label{x}{\\bfseries Results}", "Results"),
    ("\\begin{figure}[t] Caption", "Caption"),
    # Signs, math and quotes; a line break and its space.
    ("$\\alpha \\le 0.5$, ``quoted'' \\ldots", 'α ≤ 0.5, "quoted" …'),
    # A product reads as plain text does: × is a glyph the viewer keeps off its screens.
    ("a $3 \\times 3$ grid", "a 3 x 3 grid"),
    ("line one\\\\[2pt] line two\\\\ three", "line one line two three"),
    # A command named like an object's own property is any other command.
    ("\\constructor{x} y \\toString z", "x y z"),
    # The head's cut end: a reference, a dropped command or a backslash cut short is dropped; an open group's words kept.
    ("as shown by \\citep{smi", "as shown by"),
    ("as shown by \\citep", "as shown by"),
    ("ends with \\", "ends with"),
    ("open \\textbf{bold wor", "open bold wor"),
    ("\\label{fig:a", ""),
    ("\\vspace{2pt} text \\hspace", "text"),
]


@pytest.mark.parametrize(("head", "words"), READABLE_HEADS)
def test_readable_head(head, words):
    """A head's markup gives way to the words it prints, its runs of white space one space."""
    assert node(HEAD_FUNCTIONS, "readableHead(%s)" % json.dumps(head)) == words


def test_lag_texts():
    """The four reasons a row is listed in §9's words, a committed side's day, and a side not committed yet."""
    whys = ["changed", "untranslated", "source_removed", "unsure"]
    expr = "[%s,lagDate({commit:'a1b2c3d',at:'2026-12-11T09:30:12+09:00'}),lagDate(null)]" % ",".join(
        "lagWhyText(%s)" % json.dumps(w) for w in whys
    )
    assert node(["lagWhyText", "lagDate"], expr) == [
        "원문 바뀜",
        "번역 없음",
        "원문에서 지워짐",
        "가리지 못함",
        "2026-12-11",
        "커밋 전",
    ]


def test_lag_head():
    """The count while ready, a word while pending, the reason while unavailable (a bare word for an unknown one), and
    nothing while off."""
    cases = [
        ({**FACTS}, None),
        ({**FACTS, "lag_state": "pending", "lag_n": None}, None),
        ({**FACTS, "lag_state": "unavailable", "lag_n": None}, "no_git"),
        ({**FACTS, "lag_state": "unavailable", "lag_n": None}, "something_else"),
        ({**FACTS, "lag_state": "off", "lag_n": None, "linked": False}, None),
    ]
    expr = "[%s]" % ",".join("lagHead(%s,%s)" % (json.dumps(f), json.dumps(e)) for f, e in cases)
    assert node(["lagHead"], expr) == [
        {"count": 3, "say": None},
        {"count": None, "say": "계산 중"},
        {"count": None, "say": "확인 불가(git 저장소가 아님)"},
        {"count": None, "say": "확인 불가"},
        {"count": None, "say": None},
    ]


def test_switch_tip():
    """Who switched the link on or off and when (the time as the screen words it, given), on from the start with no one
    recorded, the link file unreadable, and a viewer told it cannot change it (Task 0 Step 3 #2)."""
    unread = {k: v for k, v in FACTS.items() if k not in ("at", "by")}
    cases = [
        (FACTS, False),
        ({**FACTS, "linked": False, "lag_state": "off", "lag_n": None}, False),
        (unread, False),
        ({**unread, "linked": False, "link_error": "unreadable", "lag_state": "off", "lag_n": None}, False),
        (unread, True),
    ]
    expr = "[%s]" % ",".join("switchTip(%s,%s,'12-18 14:02')" % (json.dumps(f), json.dumps(v)) for f, v in cases)
    assert node(["switchTip"], expr) == [
        "Alice Kim님이 12-18 14:02에 켰습니다",
        "Alice Kim님이 12-18 14:02에 껐습니다",
        "처음부터 켜져 있습니다",
        "연결 꺼짐(연결 상태 파일을 읽지 못함)",
        "처음부터 켜져 있습니다 · 보기 권한은 바꿀 수 없습니다",
    ]


def test_section_shown():
    """Shown while the link is on and the list is being computed, cannot be, or holds rows; not while off, for a ready
    list with no rows, or for no pair."""
    cases = [
        {**FACTS, "linked": False, "lag_state": "off", "lag_n": None},
        {**FACTS, "lag_n": 0},
        FACTS,
        {**FACTS, "lag_state": "pending", "lag_n": None},
        {**FACTS, "lag_state": "unavailable", "lag_n": None},
        None,
    ]
    expr = "[%s]" % ",".join("sectionShown(%s)" % json.dumps(f) for f in cases)
    assert node(["sectionShown"], expr) == [False, False, True, True, True, False]


def test_partner_and_linked_partner():
    """The partner of an entry in a pair, linked or not; the linked partner only while the link is on; neither for an
    entry in no pair or no entry."""
    paired = {"key": "ms", "name": "본문", "pair": FACTS}
    off = {"key": "ms", "name": "본문", "pair": {**FACTS, "linked": False}}
    alone = {"key": "nt", "name": "Notes"}
    entries = [paired, off, alone, None]
    expr = "[%s]" % ",".join("[partnerOf(%s),linkedPartner(%s)]" % (json.dumps(e), json.dumps(e)) for e in entries)
    assert node(["partnerOf", "linkedPartner"], expr) == [["en", "en"], ["en", None], [None, None], [None, None]]


def test_point_key_rounds_to_three_places():
    """Two points within a rounding of 3 places share a key; a point further off, another build or another pair
    revision does not."""
    expr = (
        "[pointKey({page:2,x:0.12341,y:0.5},'pages','r1'),pointKey({page:2,x:0.12339,y:0.5},'pages','r1'),"
        "pointKey({page:2,x:0.1246,y:0.5},'pages','r1'),pointKey({page:2,x:0.12341,y:0.5},'pages-1','r1'),"
        "pointKey({page:2,x:0.12341,y:0.5},'pages','r2')]"
    )
    keys = node(["pointKey"], expr)
    assert keys[0] == keys[1]
    assert len(set(keys[1:])) == 4


def test_point_key_tells_points_with_another_middle_apart():
    """A point asked where the person pointed may be answered from its middle (askPlaceAtPoint's second ask), so the
    same point with another middle - the pages scrolled sideways - or with none keys apart; middles within a rounding
    of 3 places share a key."""
    expr = (
        "[pointKey({page:1,x:0.75,y:0.4,middle:0.48},'b','r'),pointKey({page:1,x:0.75,y:0.4,middle:0.48004},'b','r'),"
        "pointKey({page:1,x:0.75,y:0.4,middle:0.62},'b','r'),pointKey({page:1,x:0.75,y:0.4},'b','r')]"
    )
    keys = node(["pointKey"], expr)
    assert keys[0] == keys[1]
    assert len(set(keys[1:])) == 3


def test_every_korean_string_has_an_english_entry():
    """Every Korean string the pair modules hold - the rules' tables and the strings they translate directly, the
    requests' `what` - has an entry in ui_en.json, and each note reads in English with no Korean left."""
    text = "".join(path.read_text(encoding="utf-8") for path in PAIR_MODULES)
    strings = {s for s in re.findall(r"'([^'\n]*)'", text) if HANGUL.search(s)}
    assert strings
    assert sorted(s for s in strings if s not in UI_EN) == []
    expr = (
        "[arrivalNote({pair:'en',linked:true,level:'section',how:'limit'}),lagHead(%s,'timeout').say,"
        "switchTip(%s,true,'12-18 14:02'),lagWhyText('source_removed'),lagDate(null)]"
        % (json.dumps({**FACTS, "lag_state": "unavailable"}), json.dumps(FACTS))
    )
    english = node(["arrivalNote", "lagHead", "switchTip", "lagWhyText", "lagDate"], expr, lang="en")
    assert [e for e in english if HANGUL.search(e.replace("Alice Kim", ""))] == []


class PairState(unittest.TestCase):
    """The one remembered pair-place answer, the pair touches, the lag rows (documents/state-pair.ts) and the pair
    requests (documents/api-pair.ts), run from the served script under node."""

    def served(self, names, consts, body):
        """Runs body (statements ending in a console.log of JSON) under node with the served functions names and the
        constants consts; its value."""
        js = "\n".join([*(js_const(c) for c in consts), *(extract_js_fn(n) for n in names), body])
        out = run_node(js)
        if out is None:
            pytest.skip("node is not installed")
        return json.loads(out)

    def test_remember_place_keeps_one_answer(self):
        """A second remembered answer replaces the first; forgetting leaves none."""
        body = (
            "rememberPlace('2 0.123 0.500 pages r1','ms',{pair:'en',linked:true,level:'block'});"
            "rememberPlace('3 0.200 0.100 pages r1','en',{pair:'ms',linked:true,level:'group'});"
            "const kept=PAIR_MEMO;forgetPlace();console.log(JSON.stringify([kept,PAIR_MEMO]));"
        )
        kept, after = self.served(["rememberPlace", "forgetPlace"], ["PAIR_MEMO"], body)
        assert kept == {
            "key": "3 0.200 0.100 pages r1",
            "doc": "en",
            "answer": {"pair": "ms", "linked": True, "level": "group"},
        }
        assert after is None

    def test_touch_pair_counts(self):
        """Each touch adds one."""
        body = "touchPair();touchPair();touchPair();console.log(JSON.stringify(PAIR_TOUCHES));"
        assert self.served(["touchPair"], ["PAIR_TOUCHES"], body) == 3

    def test_set_lag_keeps_the_section_open_or_closed(self):
        """setLag replaces the document, rows, next page, error and pair revision and keeps whether the section is open,
        which starts open and only setLagOpen changes."""
        row = {
            "why": "changed",
            "level": "block",
            "source": {"ranges": []},
            "translation": {"ranges": []},
            "since": None,
        }
        body = (
            "const first={...LAG};setLagOpen(false);setLag('ms',[%s],200,null,'1f3a9c0d2b47');"
            "console.log(JSON.stringify([first,LAG]));" % json.dumps(row)
        )
        first, lag = self.served(["setLag", "setLagOpen"], ["LAG"], body)
        assert first == {"doc": "", "rows": [], "next": None, "error": None, "revision": "", "open": True}
        assert lag == {
            "doc": "ms",
            "rows": [row],
            "next": 200,
            "error": None,
            "revision": "1f3a9c0d2b47",
            "open": False,
        }

    def test_requests_name_the_document_and_their_query(self):
        """Each request goes to its endpoint with the document and its own query: a point with its build, a line range,
        a page of the lag list of 200 rows, and the link with its value in the body."""
        body = (
            "const calls=[];async function api(endpoint,options){calls.push([endpoint,options.query||'',options.body||null]);"
            "return {status:200,data:{}};}"
            "(async()=>{await askPlaceAtPoint('ms',{page:2,x:0.25,y:0.5},'pages-1');"
            "await askPlaceOfLines('ms',{file:'kr/main.tex',lo:3,hi:4});await readPair('en',200);await setLink('ms',false);"
            "console.log(JSON.stringify(calls));})();"
        )
        names = ["withDocQuery", "askPlaceAtPoint", "askPlaceOfLines", "readPair", "setLink"]
        calls = self.served(names, ["LAG_PAGE_ROWS", "PAIR_LINK_SOURCE", "API_WAIT"], "var DOC='ms';" + body)
        assert calls == [
            ["GET /api/pair-place", "?page=2&x=0.25&y=0.5&pdf_build=pages-1&doc=ms", None],
            ["GET /api/pair-place", "?file=kr%2Fmain.tex&lo=3&hi=4&doc=ms", None],
            ["GET /api/pair", "?offset=200&limit=200&doc=en", None],
            ["POST /api/pair-link", "?doc=ms", {"doc": "ms", "linked": False}],
        ]

    def test_a_point_where_pointed_is_asked_again_at_its_middle_where_no_text_is(self):
        """A point carrying a middle (asked across the page where the person pointed) that finds no text there (none,
        no_text_here) is asked again at its middle, and that answer is returned; any other answer - a place, or none for
        another reason - is returned as it came, and a point without a middle is asked once."""
        body = (
            "const calls=[];let answers=[];async function api(endpoint,options){calls.push(options.query);"
            "return {status:200,data:answers.shift()};}"
            "const point={page:1,x:0.75,y:0.4,middle:0.48},cases=["
            "[point,[{level:'none',reason:'no_text_here'},{level:'block',how:'label'}]],"
            "[point,[{level:'none',reason:'no_source_here'}]],"
            "[point,[{level:'group',how:'heading'}]],"
            "[{page:1,x:0.48,y:0.4},[{level:'none',reason:'no_text_here'}]]];"
            "(async()=>{const out=[];for(const [asked,given] of cases){answers=given;calls.length=0;"
            "out.push([await askPlaceAtPoint('ms',asked,'b1'),[...calls]]);}console.log(JSON.stringify(out));})();"
        )
        got = self.served(["withDocQuery", "askPlaceAtPoint"], [], "var DOC='ms';" + body)

        def at(x):
            return "?page=1&x=%s&y=0.4&pdf_build=b1&doc=ms" % x

        assert got == [
            [{"level": "block", "how": "label"}, [at(0.75), at(0.48)]],
            [{"level": "none", "reason": "no_source_here"}, [at(0.75)]],
            [{"level": "group", "how": "heading"}, [at(0.75)]],
            [{"level": "none", "reason": "no_text_here"}, [at(0.48)]],
        ]

    def test_set_link_expects_the_named_refusals(self):
        """POST /api/pair-link comes back with its 403, 500 and 503 bodies rather than throwing, so the switch can say
        them, under the switch's own source (a later answered press clears what was said)."""
        body = (
            "let seen=null;async function api(endpoint,options){seen=[options.expect,options.source];"
            "return {status:403,data:{error:'x'}};}"
            "(async()=>{const data=await setLink('ms',true);console.log(JSON.stringify([seen,data]));})();"
        )
        (expect, source), data = self.served(
            ["withDocQuery", "setLink"], ["PAIR_LINK_SOURCE", "API_WAIT"], "var DOC='ms';" + body
        )
        assert sorted(expect) == [403, 500, 503]
        assert source == "pair-link"
        assert data == {"error": "x"}
