"""Page verdict lines while the PDF area scrolls (docs/handbook/viewer.md §판정 핀, issue #322).

Each page PDF.js draws for the first time adds its embedded fonts to document.fonts, and every font added makes the
browser lay out all the text in the page again. With the far pin cards already skipped (#305) that was every page verdict
line: the 88 lines of a 91-page figure document were about 4,300 of the 7,400 objects laid out at each font, and the
first wheel scroll through it still had 8-9 long tasks. The lines more than a view's height from the PDF area's view are
now left for the browser to skip (content-visibility:auto) at the height each is drawn at (verdict/view-far-lines.ts sortFarLines).

The cost is held by a count, not a duration, as test_viewer_list_scroll holds the cards' (helpers_trace): the layout
objects the browser lays out after a font is added, read from a Chrome trace, against the same with every line drawn and
the nodes the lines hold. What skipping must not change is held too, for the line's rules are strict: no line in or near
the view is skipped, nor the reading line, which floats, nor one holding the focus; every line stands at the height it is
drawn at, so no page moves as lines are skipped and drawn again, at any place in the document; and a line that changes
far from the view - its page's verdict saved elsewhere, its width - is measured drawn and stands at its new height, and
shows what it holds when it comes in.

A scroll also changes texts of the bar - the section and the page read -, and each of them must restyle a part of the
document only. That is a count too, of the elements in the style recalculations.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_verdict_scroll.py
"""

import json
from unittest import mock

from limn.pins.location import source as pick_source

import helpers_figure
from helpers import blank_png, ps, split_resp
from helpers_access import ALICE, talk_to
from helpers_browser import BrowserBase, settle
from helpers_csp import add_test_style
from helpers_trace import SCROLL_ADDING_FONTS, laid_out, restyled, traced

N_PAGES = 60  # each a figure with its line; the issue's document had 88
WORDS = {
    "format": "limn-verdicts/1",
    "page": True,
    "verdicts": [{"key": "채택"}, {"key": "보류"}, {"key": "삭제", "confirm": True}],
}
PAGE_PNG = blank_png(1500, 1000)  # a 3:2 figure page at 150 dpi
# The page verdict lines the browser skips now: their content is not drawn.
SKIPPED = """() => [...document.querySelectorAll('#doc .pv')]
  .filter(l => !l.querySelector(':scope>.pv-t').checkVisibility({contentVisibilityAuto: true})).length"""
# The DOM nodes (elements and text) the lines hold: the layout objects a layout of every line walks, near enough.
LINE_NODES = """() => {let n = 0; for (const l of document.querySelectorAll('#doc .pv')) {
  const w = document.createTreeWalker(l); n++; while (w.nextNode()) n++;} return n;}"""
# The pages of the lines the browser may skip (content-visibility not visible) that are in the PDF area's view or are the
# reading line, which floats: none should be. Skipping contains a line, which draws its parts on whole pixels and clips
# what reaches past its box.
HELD_IN_VIEW = """() => {const r = document.querySelector('#left').getBoundingClientRect();
  return [...document.querySelectorAll('#doc .pv')].filter(l => {const b = l.getBoundingClientRect();
    return (l.classList.contains('reading') || b.bottom > r.top && b.top < r.bottom) && getComputedStyle(l).contentVisibility !== 'visible';})
    .map(l => +l.dataset.page);}"""
# The lines whose height as they stand now is not the one they are drawn at (read with the skipping taken off every line,
# then put back): [page, standing, drawn].
HEIGHTS = """() => {const ls = [...document.querySelectorAll('#doc .pv')], at = ls.map(l => l.getBoundingClientRect().height);
  ls.forEach(l => { l.style.contentVisibility = 'visible'; }); const drawn = ls.map(l => l.getBoundingClientRect().height);
  ls.forEach(l => { l.style.contentVisibility = ''; });
  return ls.map((l, i) => [+l.dataset.page, at[i], drawn[i]]).filter(r => Math.abs(r[1] - r[2]) > 0.01);}"""
# Where every page's block stands in the document (px from the document's top).
PAGE_TOPS = """() => {const d = document.querySelector('#doc').getBoundingClientRect().top;
  return [...document.querySelectorAll('#doc .pgw')].map(w => w.getBoundingClientRect().top - d);}"""
# Scrolls the PDF area to fraction f of its range.
SCROLL_TO = "f => {const L = document.querySelector('#left'); L.scrollTop = (L.scrollHeight - L.clientHeight) * f;}"
# Puts n texts into the bar's section name one after another, each followed by a layout as in a frame of its own; returns
# how many elements of the page are drawn.
BAR_TEXTS = """n => {const at = document.querySelector('#section-current');
  for (let i = 0; i < n; i++) { at.textContent = 'section ' + i; void at.offsetHeight; }
  return [...document.querySelectorAll('*')].filter(e => e.checkVisibility({contentVisibilityAuto: true})).length;}"""
# Whether page n's line is drawn (not skipped).
DRAWN = "n => document.querySelector('#doc .pv[data-page=\"' + n + '\"]>.pv-t').checkVisibility({contentVisibilityAuto: true})"


class SixtyFigurePages(BrowserBase):
    """A figure document of sixty pages, each a figure with its page verdict line, every other one with Alice's verdict."""

    WHO = ALICE

    def setUp(self):
        """The three viewer documents, the figure's build replaced by sixty one-figure pages, its word file asking for
        page lines, and a verdict of Alice's on every odd page."""
        super().setUp()
        _ms, self.fig, _rv = helpers_figure.viewer_docs(ps.APP, ps.APP.C.src)
        (self.fig.main.parent / "figures.limnverdicts.json").write_text(json.dumps(WORDS, ensure_ascii=False), "utf-8")
        fmap = {
            "format": "limn-figure-map/1",
            "pdf": "figures.pdf",
            "pdf_sha256": "0" * 64,
            "pages": [
                {
                    "page": i,
                    "figure": "F%02d" % i,
                    "title": "[후보] F%02d · 다섯 비교 쌍의 월별 효과" % i,
                    "elements": [
                        {
                            "id": "F%02d" % i,
                            "frac": [0, 0, 1, 1],
                            "src": {"file": "src/B2_calendar.py", "lo": 12, "hi": 140},
                        }
                    ],
                }
                for i in range(1, N_PAGES + 1)
            ],
        }
        d = helpers_figure.write_build(self.fig, helpers_figure.BUILD2, fmap, pages=N_PAGES)
        for i in range(1, N_PAGES + 1):
            (d / ("page-%d.png" % i)).write_bytes(PAGE_PNG)
        patch = mock.patch.object(pick_source, "region_text", return_value="")  # pdftotext answers no text
        patch.start()
        self.addCleanup(patch.stop)
        self.verdicts = [self.verdict(n, "채택") for n in range(1, N_PAGES + 1, 2)]

    def call(self, method, path, body=None):
        """One request to the handler as Alice -> (status, JSON)."""
        data = json.dumps(body).encode() if body is not None else b""
        h = {"Host": "127.0.0.1:18999", **ALICE}
        if data:
            h.update({"Content-Type": "application/json", "Content-Length": str(len(data))})
        if method == "POST":
            h["Origin"] = "http://127.0.0.1:18999"
        raw = ("%s %s HTTP/1.1\r\n" % (method, path) + "".join("%s: %s\r\n" % kv for kv in h.items()) + "\r\n").encode()
        code, _, out = split_resp(talk_to(ps, raw + data))
        return code, json.loads(out or b"null")

    def verdict(self, n, key):
        """A verdict of Alice's on page n's whole figure, made through the API as the page line makes it; its id."""
        meta = self.call("GET", "/api/meta?doc=fig")[1]
        pg = meta["pages"][n - 1]
        pick = {"doc": "fig", "page": n, "x0": 0, "y0": 0, "x1": pg["pt_w"], "y1": pg["pt_h"], "frac": [0, 0, 1, 1]}
        code, d = self.call("POST", "/api/pick", {**pick, "pdf_build": meta["pages_build"]})
        self.assertEqual(code, 200, d)
        body = {k: d[k] for k in helpers_figure.SAVE_LINE if d.get(k) is not None}
        body.update(scope=d["default_level"], doc="fig", note="", verdict=key)
        code, made = self.call("POST", "/api/pin", body)
        self.assertEqual(code, 200, made)
        return made["id"]


class ManyLinesWhileThePdfScrolls(SixtyFigurePages):
    """The sixty pages on a 1400x850 desktop with the pin panel open: a line under every page."""

    def on_fig(self, must_skip=True):
        """The viewer showing the figure document from its top, settled, once most lines are skipped - or, unless
        must_skip, once 8s have passed without that."""
        from playwright.sync_api import TimeoutError as PlaywrightTimeout  # the module loads without Playwright

        page = self.open(len(self.verdicts))
        page.evaluate("k=>switchDoc(k)", "fig")
        page.wait_for_function("META&&META.doc==='fig'&&document.querySelectorAll('#doc .pv').length===%d" % N_PAGES)
        settle(page)
        try:
            page.wait_for_function("(%s)() > %d" % (SKIPPED, N_PAGES // 2), timeout=8000)
        except PlaywrightTimeout:
            if must_skip:
                self.fail("the lines far from the view are drawn")
        return page

    def test_a_font_added_while_the_pdf_scrolls_lays_out_the_lines_near_the_view_only(self):
        """Eight fonts added as the PDF area scrolls, then eight more with every line drawn (as before the fix): the
        largest layout of the first eight walks fewer objects than that of the second by more than half of what the
        lines hold. The rest of the page - the pages, the open panel's thirty cards, the bars - is as large as the lines
        here, so the bound is on what skipping takes out, not on the whole. Before the fix the two were the same (2,913
        objects; 1,569 with it)."""
        page = self.on_fig(must_skip=False)  # with nothing skipped the bound says what a font cost
        nodes = page.evaluate(LINE_NODES)
        long, events = traced(page, SCROLL_ADDING_FONTS, 8)
        laid = laid_out(events)
        self.assertTrue(laid, "no layout in the trace")
        add_test_style(page, "#doc .pv{content-visibility:visible!important}")
        settle(page)
        _, events = traced(page, SCROLL_ADDING_FONTS, 8)
        drawn = laid_out(events)
        self.assertLess(
            max(laid),
            max(drawn) - nodes // 2,
            "a font added while the PDF area scrolled laid out %d objects, %d with every line drawn; the lines hold %d nodes"
            " (layouts %s, long tasks %s ms)" % (max(laid), max(drawn), nodes, sorted(laid, reverse=True)[:8], long),
        )

    def test_a_text_of_the_bar_restyles_fewer_elements_than_are_drawn(self):
        """The bar names the section and counts the page that is read, so most steps of a scroll change a text of it. Chromium
        keeps one list of what the style rules with :has() style inside the box they ask about, and at any change of a
        text it restyles every element on that list, wherever the text is. A rule that names nothing there
        ('.pv-t:has(>.pv-undo)>*') puts every element on it. Two such rules of the page line did: 1,815 elements at each text,
        with about 950 drawn, against 494 without them, and nearly three times the style work in a scroll."""
        page = self.on_fig(must_skip=False)
        page.evaluate("clearInterval(LIGHT_TIMER)")  # no poll's redraw is counted
        settle(page)
        drawn, events = traced(page, BAR_TEXTS, 5)
        counts = restyled(events)
        self.assertGreaterEqual(len(counts), 5, "a text without a style recalculation in the trace")
        self.assertLess(max(counts), drawn, "elements restyled at each text of the bar: %s" % counts)

    def test_through_the_document_no_page_moves_and_no_line_near_the_view_is_skipped(self):
        """From the top to the end in steps: at each, lines are skipped, none in the view nor the reading line is, every
        line stands at the height it is drawn at, and every page stands where it stood at the top."""
        page = self.on_fig()
        tops = page.evaluate(PAGE_TOPS)
        for at in (0, 0.2, 0.45, 0.7, 1):
            with self.subTest(at=at):
                page.evaluate(SCROLL_TO, at)
                settle(page)
                self.assertGreater(page.evaluate(SKIPPED), N_PAGES // 2, "the lines far from the view are drawn")
                self.assertEqual(page.evaluate(HELD_IN_VIEW), [], "lines in view or reading that the browser may skip")
                self.assertEqual(
                    page.evaluate(HEIGHTS), [], "lines that stand at another height than they are drawn at"
                )
                moved = [
                    (i + 1, a, b)
                    for i, (a, b) in enumerate(zip(tops, page.evaluate(PAGE_TOPS), strict=True))
                    if abs(a - b) > 0.01
                ]
                self.assertEqual(moved, [], "pages that moved")

    def skipped(self, page, n):
        """Wait until page n's line is skipped: a line drawn for a measure (HEIGHTS, fitPageLines) is skipped again a frame
        after the browser has seen it out of view, so its standing height is the one it is skipped at."""
        from playwright.sync_api import TimeoutError as PlaywrightTimeout  # the module loads without Playwright

        try:
            page.wait_for_function("!(%s)(%d)" % (DRAWN, n), timeout=8000)
        except PlaywrightTimeout:
            self.fail("page %d's line, far from the view, is drawn" % n)

    def test_a_line_changed_far_from_the_view_stands_at_its_new_height_and_shows_it(self):
        """Far below the view: a verdict saved elsewhere on an empty page's line, then the line made narrow enough to
        stack - each time it is measured drawn and, skipped, stands at its new height; scrolled to, it shows the
        verdict. A line holding the focus is drawn wherever it is."""
        page = self.on_fig()
        n = N_PAGES - 2  # an even page: no verdict yet
        line = '#doc .pv[data-page="%d"]' % n
        self.skipped(page, n)
        made = self.verdict(n, "보류")
        self.assertTrue(page.evaluate("loadPinsNow()"), "the list was not read again")  # its own read, or the poll's
        settle(page)
        self.skipped(page, n)
        self.assertEqual(page.evaluate(HEIGHTS), [], "lines that stand at another height than they are drawn at")
        self.skipped(page, n)
        before = page.evaluate("s => document.querySelector(s).getBoundingClientRect().height", line)
        # by a rule: a width on the line itself lasts until a redraw, a poll's too, writes its own again (sizePageLines)
        add_test_style(page, "body.test-narrow %s{width:300px!important}" % line)
        page.evaluate(
            "s => {document.body.classList.add('test-narrow'); fitPageLines([document.querySelector(s)]);}", line
        )
        settle(page)
        self.skipped(page, n)
        got = page.evaluate(
            "s => {const l = document.querySelector(s); return [l.classList.contains('pv-stack'), l.getBoundingClientRect().height];}",
            line,
        )
        self.assertEqual(got[0], True, "a 300px line did not stack")
        self.assertGreater(got[1], before + 8, "the stacked line stands at its old height")
        self.assertEqual(page.evaluate(HEIGHTS), [], "lines that stand at another height than they are drawn at")
        page.evaluate("s => document.querySelector(s + ' button.vd-b').focus({preventScroll: true})", line)
        self.assertEqual(
            page.evaluate("s => getComputedStyle(document.querySelector(s)).contentVisibility", line), "visible"
        )
        page.evaluate("document.activeElement.blur()")
        page.evaluate("()=>{document.body.classList.remove('test-narrow'); sizePageLines();}")
        page.evaluate("s => document.querySelector(s).parentElement.scrollIntoView({block: 'center'})", line)
        settle(page)
        self.assertTrue(page.evaluate(DRAWN, n), "the line scrolled to is skipped")
        self.assertIn("#%d" % made, page.evaluate("s => document.querySelector(s + ' .pv-ref').textContent", line))
        self.assertEqual(page.evaluate(HELD_IN_VIEW), [], "lines in view or reading that the browser may skip")
        self.assertEqual(page.evaluate(HEIGHTS), [], "lines that stand at another height than they are drawn at")

    def test_a_window_made_only_shorter_keeps_far_a_views_height_away(self):
        """A desktop with a saved scale made 300px shorter: the scale stays (autoFitWidth), so no line is fitted again, and the
        observer's margin still follows the PDF area's new height - a line is far a view's height away, not the old
        one's."""
        page = self.on_fig()
        page.evaluate("setScale(PAGE_SCALE, true)")  # a saved scale: a new window size keeps it
        settle(page)
        self.assertIsNotNone(page.evaluate("savedScale()"))
        margin = "() => [document.querySelector('#left').clientHeight, FAR_OBSERVER.rootMargin]"
        h, m = page.evaluate(margin)
        self.assertEqual(m, "%dpx 0px %dpx 0px" % (h, h))
        page.set_viewport_size({"width": 1400, "height": 550})
        settle(page)
        h2, m = page.evaluate(margin)
        self.assertLess(h2, h - 200)
        self.assertEqual(m, "%dpx 0px %dpx 0px" % (h2, h2), "the observer's margin kept the old height")


# The summaries under the pages the browser skips now (beside the pages: verdict/view-panel.ts), the pages of those in the PDF
# area's view that it may skip, and whether the panel may be skipped.
SUMS_SKIPPED = """() => [...document.querySelectorAll('#doc .pv-sum')].filter(s => !s.querySelector('.pv-sum-id').checkVisibility({contentVisibilityAuto: true})).length"""
SUMS_HELD_IN_VIEW = """() => {const r = document.querySelector('#left').getBoundingClientRect();
  return [...document.querySelectorAll('#doc .pv-sum')].filter(s => {const b = s.getBoundingClientRect(); return b.bottom > r.top && b.top < r.bottom && getComputedStyle(s).contentVisibility !== 'visible';})
    .map(s => +s.dataset.page);}"""


class ManySummariesWhileThePdfScrolls(SixtyFigurePages):
    """The sixty pages on a 1920x1080 desktop with the pin panel closed: the page verdict panel beside the pages
    (docs/handbook/viewer.md §판정 패널) and a one-row summary under each page, which the browser skips far from the view
    as it skips a far line."""

    def test_far_summaries_are_skipped_and_none_in_view_nor_the_panel_and_no_page_moves(self):
        """From the top to the end in steps: at each, most summaries are skipped, none in the view is, the panel is drawn,
        and every page stands where it stood at the top."""
        page = self.open(len(self.verdicts), viewport={"width": 1920, "height": 1080})
        page.evaluate("setSide(false)")
        page.evaluate("k=>switchDoc(k)", "fig")
        page.wait_for_function(
            "META&&META.doc==='fig'&&document.getElementById('pv-panel')&&document.querySelectorAll('#doc .pv-sum').length===%d"
            % N_PAGES
        )
        settle(page)
        page.wait_for_function("(%s)() > %d" % (SUMS_SKIPPED, N_PAGES // 2), timeout=8000)
        tops = page.evaluate(PAGE_TOPS)
        for at in (0, 0.2, 0.45, 0.7, 1):
            with self.subTest(at=at):
                page.evaluate(SCROLL_TO, at)
                settle(page)
                self.assertGreater(
                    page.evaluate(SUMS_SKIPPED), N_PAGES // 2, "the summaries far from the view are drawn"
                )
                self.assertEqual(page.evaluate(SUMS_HELD_IN_VIEW), [], "summaries in view that the browser may skip")
                self.assertEqual(
                    page.evaluate("()=>getComputedStyle(document.getElementById('pv-panel')).contentVisibility"),
                    "visible",
                )
                self.assertEqual(page.evaluate("()=>document.querySelectorAll('#doc .pgw>.pv').length"), 0)
                moved = [
                    (i + 1, a, b)
                    for i, (a, b) in enumerate(zip(tops, page.evaluate(PAGE_TOPS), strict=True))
                    if abs(a - b) > 0.01
                ]
                self.assertEqual(moved, [], "pages that moved")
