"""What a finger's double tap and long press take from the printed text of a page (docs/handbook/viewer.md §모바일 레이아웃).

A paper set in two columns, on a phone: the double tap makes the tapped column fill the screen.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_touch_text.py
"""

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
    """The two-column paper in the real viewer on a phone."""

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
