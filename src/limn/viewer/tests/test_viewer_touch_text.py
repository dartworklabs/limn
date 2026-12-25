"""What a finger's double tap and long press take from the printed text of a page (docs/handbook/viewer.md §모바일 레이아웃).

A paper set in two columns, on a phone: the double tap makes the tapped column fill the screen, and the long press marks
and quotes the paragraph it picks.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_touch_text.py
"""

from urllib.parse import urlparse

from limn.viewer.tests.test_viewer_search import PDF_READY, build_dir, put_build, search_pdf

from helpers import ps
from helpers_browser import BrowserBase, settle

PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
PAGE_WIDTH, PAGE_HEIGHT = 612, 792
# The two columns' left edges, in points, and the lines of each: 12pt Helvetica at a 14pt pitch, every line full but the
# paragraph's last, with 30pt between the two paragraphs of a column.
LEFT_X, RIGHT_X = 72, 330
FIRST = ("The measured rooms were chosen from", "three schools with rather different", "heating and window habits.")
SECOND = ("Sensors stood at the height of a chair", "and were read every five minutes until", "the term ended.")
TITLE = "A title that runs across both of the columns of this small paper"


def paper():
    """One page: a title across both columns, then the two paragraphs in each column."""
    lines = [(100, 720, [("F1", TITLE)])]
    for x in (LEFT_X, RIGHT_X):
        lines += [(x, 660 - 14 * i, [("F1", text)]) for i, text in enumerate(FIRST)]
        lines += [(x, 600 - 14 * i, [("F1", text)]) for i, text in enumerate(SECOND)]
    return search_pdf([lines, []])


class TouchText(BrowserBase):
    """The two-column paper in the real viewer on a phone. cut: no pick reaches the server."""

    cut = False

    def setUp(self):
        """Put the paper on screen as the manuscript's build."""
        super().setUp()
        doc = ps.APP.docs[0]
        put_build(doc, build_dir(doc).name, paper(), 2)

    def view(self):
        """The viewer on the phone with the paper drawn."""
        page = self.open(0, **PHONE)
        page.wait_for_function(PDF_READY, timeout=20000)
        settle(page)
        return page

    def route(self, route):
        """The fixture's routes, with a pick answered for the rectangle it asked about, as the server does."""
        request = route.request
        if urlparse(request.url).path == "/api/pick":
            self.asked = request.post_data_json
            if self.cut:
                return route.abort()
            self.PICK = {"frac": self.asked["frac"], "pdf_build": self.asked["pdf_build"], "quote": ""}
        return super().route(route)

    def at(self, page, x, y):
        """Where the point x, y of page 1, in points from its top left corner, stands on the screen."""
        box = page.locator("#p1").bounding_box()
        return box["x"] + box["width"] * x / PAGE_WIDTH, box["y"] + box["height"] * y / PAGE_HEIGHT

    def double_tap(self, page, x, y):
        """Two taps at that point within the double tap's time, however busy the machine: the page's clock stands still
        for them. Waits for the zoom."""
        before = page.evaluate("PAGE_SCALE")
        page.evaluate("(t=>{performance.now=()=>t})(performance.now())")
        spot = self.at(page, x, y)
        page.touchscreen.tap(*spot)
        page.touchscreen.tap(*spot)
        page.evaluate("void delete performance.now")
        page.wait_for_function("s=>Math.abs(PAGE_SCALE-s)>s*0.05", arg=before, timeout=5000)
        settle(page)

    def test_a_double_tap_fits_the_tapped_column_to_the_screen(self):
        """Both edges of the tapped column are on screen with little white beside them, the tapped line stays under the
        finger, and a second double tap shows the whole page again."""
        longest = max(FIRST + SECOND, key=len)
        for name, x in (("left", LEFT_X), ("right", RIGHT_X)):
            with self.subTest(column=name):
                page = self.view()
                fit = page.evaluate("PAGE_SCALE")
                line = self.at(page, x + 40, 142)[1]
                self.double_tap(page, x + 40, 142)
                start = self.at(page, x, 0)[0]
                end = self.at(page, x + 5.2 * len(longest), 0)[0]
                self.assertGreaterEqual(start, 8)
                self.assertLessEqual(start, 20)
                self.assertGreater(end, 330)
                self.assertLessEqual(end, 390)
                self.assertAlmostEqual(self.at(page, x + 40, 142)[1], line, delta=2)
                self.double_tap(page, x + 40, 142)
                self.assertAlmostEqual(page.evaluate("PAGE_SCALE"), fit, places=3)

    def test_a_double_tap_on_a_line_across_both_columns_is_twice_the_width(self):
        """The title belongs to no column: the page goes to twice its width around the finger, as on any other page."""
        page = self.view()
        fit = page.evaluate("PAGE_SCALE")
        self.double_tap(page, 250, 68)
        self.assertAlmostEqual(page.evaluate("PAGE_SCALE") / fit, 2, delta=0.02)

    def long_press(self, page, x, y):
        """A finger held on that point until the viewer picks; what is marked, quoted and asked about, in page points."""
        cdp = page.context.new_cdp_session(page)
        spot = self.at(page, x, y)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": spot[0], "y": spot[1]}]})
        page.wait_for_function("COMPOSE.current&&!COMPOSE.picking", timeout=8000)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        settle(page)
        marked = page.evaluate(
            """() => { const page = document.querySelector('#p1').getBoundingClientRect();
              return [COMPOSE.box, ...document.querySelectorAll('.sel-part')].map(e => { const r = e.getBoundingClientRect();
                return [(r.left - page.left) / page.width * 612, (r.top - page.top) / page.height * 792].map(Math.round); }); }"""
        )
        quote = page.evaluate("COMPOSE.current.quote")
        return marked, quote, [self.asked[key] for key in ("x0", "y0", "x1", "y1")]

    def test_a_long_press_marks_and_quotes_the_paragraph_it_picks(self):
        """Every line of the pressed paragraph is marked, no line of the next one or of the other column, and the quote is
        the paragraph's words - from any of its lines, and from the white space over it."""
        for name, x, y in (("on a line", LEFT_X + 60, 156), ("over the paragraph", LEFT_X + 60, 116)):
            with self.subTest(press=name):
                marked, quote, asked = self.long_press(self.view(), x, y)
                self.assertEqual(quote, " ".join(FIRST))
                self.assertEqual(len(marked), len(FIRST))
                for left, _ in marked:
                    self.assertAlmostEqual(left, LEFT_X, delta=1)
                self.assertLess(asked[1], 132)
                self.assertGreater(asked[3], 156)
                self.assertLess(asked[3], 180)

    def test_a_long_press_away_from_the_text_asks_about_the_point(self):
        """The empty foot of the page has no paragraph: the small box around the point is asked about, as it is on a
        figure."""
        marked, quote, asked = self.long_press(self.view(), LEFT_X + 60, 600)
        self.assertEqual(len(marked), 1)
        self.assertFalse(quote)
        self.assertAlmostEqual(asked[2] - asked[0], 0.14 * PAGE_WIDTH, delta=1)
        self.assertAlmostEqual(asked[3] - asked[1], 0.012 * PAGE_HEIGHT, delta=1)

    def test_a_paragraph_picked_while_cut_off_is_kept_with_all_its_lines(self):
        """The server reads the words of a kept pin from its box when the connection is back. A box from the paragraph's
        first letter to its last is a narrow strip where the last line is short, and holds a few letters of each line, so
        the box that is kept holds every line whole and nothing of the other column."""
        self.cut = True
        page = self.view()
        self.long_press(page, LEFT_X + 40, 206)
        kept = page.evaluate(
            "(({offline,frac,rect})=>({offline,frac,rect}))(COMPOSE.current)",
        )
        self.assertTrue(kept["offline"])
        left, top, width, height = kept["frac"]
        self.assertAlmostEqual(left * PAGE_WIDTH, LEFT_X, delta=3)
        self.assertGreater((left + width) * PAGE_WIDTH, LEFT_X + 180)
        self.assertLess((left + width) * PAGE_WIDTH, RIGHT_X)
        self.assertLess(top * PAGE_HEIGHT, PAGE_HEIGHT - 600)
        self.assertGreater((top + height) * PAGE_HEIGHT, PAGE_HEIGHT - 600 + 28)
        self.assertLess((top + height) * PAGE_HEIGHT, PAGE_HEIGHT - 600 + 42)
        rect = kept["rect"]
        for have, want in zip(
            (rect["x0"], rect["y0"], rect["x1"], rect["y1"]),
            (left * PAGE_WIDTH, top * PAGE_HEIGHT, (left + width) * PAGE_WIDTH, (top + height) * PAGE_HEIGHT),
            strict=True,
        ):
            self.assertAlmostEqual(have, want, delta=0.1)
