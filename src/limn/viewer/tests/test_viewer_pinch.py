"""Two fingers on the PDF zoom it, and only two on the PDF (docs/handbook/viewer.md §PDF 영역 전용 확대).

A tablet is held with a thumb on its edge, where the panel is, and a third finger brushes the screen in the middle of a
pinch. Neither may change what the fingers on the pages do: one finger on them never zooms, and two go on zooming.

The pages are the real three-page PDF of test_viewer_search over the in-process server, in Chromium; the fingers are
CDP touches, which the browser binds to the element each one lands on.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_pinch.py
"""

from limn.viewer.tests.test_viewer_search import PHONES, SearchBase

from helpers import add_pin
from helpers_access import ALICE_ACTOR
from helpers_browser import settle

# A tablet whose panel lies over the document, and a phone.
OVERLAY = {"viewport": {"width": 860, "height": 1000}, "has_touch": True}
PHONE = next(iter(PHONES.values()))
WIDTH = "document.getElementById('p1').getBoundingClientRect().width"


class PinchFingers(SearchBase):
    """Which fingers a pinch counts."""

    def fingers(self, page):
        """touch(kind, *points): one CDP touch event with the fingers now down, each point [id, x, y]; a touchEnd names
        the fingers that lift. The page has drawn a frame since when it returns."""
        cdp = page.context.new_cdp_session(page)

        def touch(kind, *points):
            """Send one event and let its frame pass."""
            down = [{"id": number, "x": x, "y": y} for number, x, y in points]
            cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": down})
            page.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")

        return touch

    def test_a_thumb_on_the_panel_and_a_finger_on_a_page_do_not_zoom(self):
        """The thumb that holds the tablet rests on the open panel: a finger moving over the PDF leaves the pages their
        size."""
        page = self.view(OVERLAY)
        page.evaluate("setSide(true)")
        settle(page)
        panel = page.locator("#right").bounding_box()
        thumb = [1, panel["x"] + panel["width"] - 20, panel["y"] + panel["height"] - 60]
        self.assertTrue(page.evaluate("([, x, y]) => !!document.elementFromPoint(x, y).closest('#right')", thumb))
        x, y = 120, 500
        self.assertTrue(page.evaluate("([x, y]) => !!document.elementFromPoint(x, y).closest('#p1')", [x, y]))
        width = page.evaluate(WIDTH)
        touch = self.fingers(page)
        touch("touchStart", thumb)
        touch("touchStart", thumb, [2, x, y])
        for step in (40, 80, 120):
            touch("touchMove", thumb, [2, x + step, y - step])
        self.assertAlmostEqual(page.evaluate(WIDTH), width, delta=0.01)
        touch("touchEnd")
        settle(page)
        self.assertAlmostEqual(page.evaluate(WIDTH), width, delta=0.01)

    def thumb_on_the_panel(self, page):
        """Open the tablet's panel, zoom the pages past their area, and return the point of a thumb resting on the
        panel."""
        page.evaluate("setSide(true)")
        page.evaluate("zoomTo(PAGE_SCALE * 2)")
        settle(page)
        panel = page.locator("#right").bounding_box()
        return [1, panel["x"] + panel["width"] - 20, panel["y"] + panel["height"] - 60]

    def test_a_finger_scrolls_the_pages_while_a_thumb_rests_on_the_panel(self):
        """The pages go with the finger, both ways, as they do for one finger alone, and keep their size."""
        page = self.view(OVERLAY)
        thumb = self.thumb_on_the_panel(page)
        touch, place = self.fingers(page), "[$('#left').scrollLeft, $('#left').scrollTop]"
        width = page.evaluate(WIDTH)
        touch("touchStart", thumb)
        touch("touchStart", thumb, [2, 300, 450])
        touch("touchMove", thumb, [2, 280, 400])  # the browser's own scroll would have begun by now
        left, top = page.evaluate(place)
        touch("touchMove", thumb, [2, 250, 330])
        touch("touchMove", thumb, [2, 230, 250])
        self.assertEqual(page.evaluate(place), [left + 50, top + 150])
        touch("touchMove", thumb, [2, 230, 280])
        self.assertEqual(page.evaluate(place), [left + 50, top + 120])
        touch("touchEnd", [2, 230, 280])
        touch("touchStart", thumb, [2, 400, 480])  # the finger lands elsewhere: the pages stay until it moves
        touch("touchMove", thumb, [2, 402, 476])
        self.assertEqual(page.evaluate(place), [left + 50, top + 120])
        touch("touchEnd")
        settle(page)
        self.assertAlmostEqual(page.evaluate(WIDTH), width, delta=0.01)
        self.assertFalse(page.evaluate("!!COMPOSE.box"))

    def test_a_long_press_picks_while_a_thumb_rests_on_the_panel(self):
        """The finger that rests on a page picks its paragraph as it does alone; the one that lands on the page beside
        it makes it a pinch, as ever."""
        page = self.view(OVERLAY)
        thumb = self.thumb_on_the_panel(page)
        touch = self.fingers(page)
        touch("touchStart", thumb)
        touch("touchStart", thumb, [2, 200, 400])
        self.assertTrue(page.evaluate("!!LONG_PRESS"))
        touch("touchStart", thumb, [2, 200, 400], [3, 300, 400])
        self.assertFalse(page.evaluate("!!LONG_PRESS"))
        touch("touchEnd", [2, 200, 400], [3, 300, 400])
        touch("touchStart", thumb, [2, 200, 400])
        page.wait_for_function("!!COMPOSE.box")
        touch("touchEnd")
        settle(page)

    def test_a_pinch_goes_on_after_a_third_finger_lifts(self):
        """A third finger lands on the page and lifts while two are zooming: the two that stay zoom on from the spread
        they have."""
        page = self.view(PHONE)
        settle(page)
        box = page.locator("#p1").bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + 200
        touch = self.fingers(page)

        def pair(spread):
            """The two zooming fingers, `spread` px each side of the middle."""
            return [1, x - spread, y], [2, x + spread, y]

        width = page.evaluate(WIDTH)
        touch("touchStart", *pair(40))
        touch("touchMove", *pair(60))
        self.assertAlmostEqual(page.evaluate(WIDTH) / width, 1.5, delta=0.02)
        third = [3, x, y + 60]
        touch("touchStart", *pair(60), third)
        touch("touchEnd", third)
        self.assertAlmostEqual(page.evaluate(WIDTH) / width, 1.5, delta=0.02)
        touch("touchMove", *pair(80))
        self.assertAlmostEqual(page.evaluate(WIDTH) / width, 2.0, delta=0.03)
        touch("touchEnd")
        settle(page)

    def test_a_finger_on_a_badge_pinches_on_after_the_marks_are_drawn_again(self):
        """A finger rests on a pin's number badge while the pin list is read again with another note, which draws the
        mark anew and takes the badge it touched away. It is on the page as before: with a second finger it pinches,
        and a redraw in the middle of the pinch does not end it."""
        record = {"file": str(self.main), "page": 1, "lo": 4, "hi": 5, "note": "pinned", "frac": [0.3, 0.3, 0.4, 0.05]}
        add_pin(record, ALICE_ACTOR)
        page = self.view(PHONE)
        page.locator(".mark button.mark-jump").wait_for()
        settle(page)
        badge = page.locator(".mark button.mark-jump").bounding_box()
        x, y = badge["x"] + badge["width"] / 2, badge["y"] + badge["height"] / 2
        # its note is another one each time: a pin that is as it was keeps the badge it has
        redraw = """() => {const badge = document.querySelector('.mark button.mark-jump'); PINS[0].note += '!'; marks();
          return badge.isConnected;}"""
        width = page.evaluate(WIDTH)
        touch = self.fingers(page)
        touch("touchStart", [1, x, y])
        self.assertFalse(page.evaluate(redraw))
        touch("touchStart", [1, x, y], [2, x + 80, y])
        touch("touchMove", [1, x, y], [2, x + 120, y])
        self.assertAlmostEqual(page.evaluate(WIDTH) / width, 1.5, delta=0.02)
        page.evaluate(redraw)
        touch("touchMove", [1, x, y], [2, x + 160, y])
        self.assertAlmostEqual(page.evaluate(WIDTH) / width, 2.0, delta=0.03)
        touch("touchEnd")
        settle(page)
