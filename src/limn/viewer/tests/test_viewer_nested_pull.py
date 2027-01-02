"""A pull-down on a list that scrolls inside a bottom sheet (docs/handbook/viewer.md §모바일 레이아웃, §패널 폭과 시트 높이).

A sheet follows a finger that pulls it down from its top. The phone's navigation sheet holds a list that scrolls by
itself, the pages (#ns-pages), opened with the current page in its middle: a pull-down on it is how a person goes back
to the pages before. The sheet took that pull whenever the sheet itself stood at its top, so the list could not be
scrolled back and a longer pull closed the sheet. The finger is a real touch, whose scroll the browser makes itself.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_nested_pull.py
"""

from limn.viewer.tests.test_viewer_search import PHONES, FiveDocsBase

from helpers_browser import Finger, settle

# How far the page list is scrolled, how far the sheet is pulled down, and whether it is open.
LIST = """() => {const sheet = document.querySelector('#nav-sheet');
  return {scrolled: document.querySelector('#ns-pages').scrollTop, pulled: sheet.style.transform, open: sheet.open};}"""


class PullInsideAList(FiveDocsBase):
    """The phone's navigation sheet with the fourteen pages of the manuscript in its page list."""

    def navigation_sheet(self, scrolled):
        """The sheet open, its page list scrolled down by `scrolled` px, and a finger down on the list's upper part."""
        page = self.view(next(iter(PHONES.values())))
        page.tap("#btn-pos")
        page.wait_for_function("document.querySelector('#nav-sheet').open")
        settle(page)
        page.evaluate("top => {document.querySelector('#ns-pages').scrollTop = top;}", scrolled)
        settle(page)
        self.assertEqual(page.evaluate(LIST), {"scrolled": scrolled, "pulled": "", "open": True})
        box = page.locator("#ns-pages").bounding_box()
        finger = Finger(page.context.new_cdp_session(page)).down(box["x"] + box["width"] / 2, box["y"] + 20)
        return page, finger

    def test_a_scrolled_list_scrolls_back_and_the_sheet_stays(self):
        """The pull is the list's: it goes back toward its first page, and the sheet neither moves nor closes."""
        page, finger = self.navigation_sheet(300)
        x, y = finger.xy
        finger.glide(x, y + 130)
        self.assertEqual(page.evaluate(LIST)["pulled"], "")
        finger.up()
        settle(page)
        now = page.evaluate(LIST)
        self.assertLess(now["scrolled"], 240)
        self.assertTrue(now["open"])

    def test_a_list_at_its_top_hands_the_pull_to_the_sheet(self):
        """Nothing is left to scroll back: the sheet follows the finger, as from anywhere else on it."""
        page, finger = self.navigation_sheet(0)
        x, y = finger.xy
        finger.glide(x, y + 100)
        self.assertEqual(page.evaluate(LIST)["pulled"], "translateY(100px)")
        finger.up()
