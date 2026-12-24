"""Gestures on the PDF pages that never end as they began (docs/handbook/viewer.md §조작 한눈에).

A press on a page is held between two events, and either can go missing. The release of a mouse button never comes when a
menu or a dialog of the system takes it (a Ctrl+click on macOS), another pointer can come down while a button is held,
and a build with another page count takes the pages from under the hand. What the gesture left - its box, its pick, its
place - must end with it: no box stands on a page that no selection owns, and nothing is picked where nobody drew.

The pages are the real three-page PDF of test_viewer_search over the in-process server, in Chromium.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_lost_gestures.py
"""

from limn.viewer.tests.test_viewer_search import (
    DESKTOP,
    PHONES,
    SearchBase,
    long_pages,
    put_build,
    search_pdf,
)

from helpers_browser import settle

PHONE = next(iter(PHONES.values()))
# The selection boxes on the pages: every one, and those still being drawn (a box waiting for its note is .pending).
BOXES = """[document.querySelectorAll('.pg .sel:not(.quoted)').length,
  document.querySelectorAll('.pg .sel:not(.pending,.quoted)').length]"""


class LostGesture(SearchBase):
    """The helpers that hold a gesture open and take the pages away under it."""

    def setUp(self):
        """Count the picks the viewer asks for."""
        super().setUp()
        self.picks = []

    def open_viewer(self, device=DESKTOP):
        """The viewer on device, with a count of its POST /api/pick requests in self.picks."""
        page = self.view(device)
        page.on("request", lambda request: self.picks.append(request) if "/api/pick" in request.url else None)
        return page

    def spot(self, page, x, y, number=1):
        """The point at fractions (x, y) of page `number`, in the viewport."""
        box = page.locator("#p%d" % number).bounding_box()
        return box["x"] + box["width"] * x, box["y"] + box["height"] * y

    def other_build(self, page, pages):
        """Finish a build of `pages` pages on the server, and return how the page takes it: an expression that puts it on
        screen at once, as the light poll does once the build is done."""
        put_build(self.doc, "pages-20261001100000", search_pdf(long_pages(pages)), pages)
        page.evaluate("async () => {window.__meta = (await (await fetch('/api/meta')).json());}")
        self.assertEqual(page.evaluate("window.__meta.pages.length"), pages)
        return "refreshDoc(window.__meta)"


class LostMouse(LostGesture):
    """A mouse button whose release never came."""

    def test_a_mouse_that_moves_with_its_button_up_draws_no_more(self):
        """The release went to a menu of the system: the box being drawn goes at the next move, and the next drag
        makes the one selection."""
        page = self.open_viewer()
        cdp = page.context.new_cdp_session(page)

        def mouse(kind, x, y, buttons):
            """One mouse event at fractions (x, y) of page 1 with `buttons` held."""
            at_x, at_y = self.spot(page, x, y)
            cdp.send(
                "Input.dispatchMouseEvent",
                {"type": kind, "x": at_x, "y": at_y, "button": "left" if buttons else "none", "buttons": buttons}
                | ({"clickCount": 1} if kind == "mousePressed" else {}),
            )

        mouse("mousePressed", 0.2, 0.5, 1)
        mouse("mouseMoved", 0.4, 0.55, 1)
        self.assertEqual(page.evaluate(BOXES), [1, 1])
        mouse("mouseMoved", 0.6, 0.6, 0)
        self.assertEqual(page.evaluate(BOXES), [0, 0])
        page.mouse.move(*self.spot(page, 0.1, 0.05))
        page.mouse.down()
        page.mouse.move(*self.spot(page, 0.8, 0.2), steps=4)
        page.mouse.up()
        page.wait_for_function("!!COMPOSE.box")
        settle(page)
        self.assertEqual(page.evaluate(BOXES)[1], 0)
        self.assertEqual(len(self.picks), 1)

    def test_a_finger_down_while_the_button_is_held_leaves_no_box_behind(self):
        """[선택] is on, the mouse is drawing and a finger draws too: the finger's selection is the one that stands."""
        page = self.open_viewer({**DESKTOP, "has_touch": True})
        page.evaluate("setSelectMode(true)")
        page.mouse.move(*self.spot(page, 0.2, 0.5))
        page.mouse.down()
        page.mouse.move(*self.spot(page, 0.4, 0.55), steps=3)
        self.assertEqual(page.evaluate(BOXES), [1, 1])
        cdp = page.context.new_cdp_session(page)
        for kind, points in (
            ("touchStart", [(0.1, 0.05)]),
            ("touchMove", [(0.5, 0.15)]),
            ("touchMove", [(0.8, 0.2)]),
            ("touchEnd", []),
        ):
            at = [self.spot(page, *point) for point in points]
            cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [{"x": x, "y": y} for x, y in at]})
        page.mouse.up()
        page.wait_for_function("!!COMPOSE.box")
        settle(page)
        self.assertEqual(page.evaluate(BOXES)[1], 0)
        self.assertEqual(len(self.picks), 1)


class PagesReplaced(LostGesture):
    """A build with another page count that comes in the middle of a gesture."""

    def test_a_drag_ends_with_the_page_it_was_drawn_on(self):
        """The page under the hand is gone, and with it what the drag measured: the release selects nothing."""
        page = self.open_viewer()
        arrive = self.other_build(page, 5)
        page.mouse.move(*self.spot(page, 0.2, 0.1))
        page.mouse.down()
        page.mouse.move(*self.spot(page, 0.4, 0.15), steps=3)
        page.evaluate("async () => {await %s;}" % arrive)
        self.assertEqual(page.evaluate("document.querySelectorAll('.pg').length"), 5)
        page.mouse.move(*self.spot(page, 0.6, 0.2), steps=3)
        page.mouse.up()
        settle(page)
        self.assertEqual(page.evaluate(BOXES), [0, 0])
        self.assertEqual(self.picks, [])
        self.assertTrue(page.evaluate("$('#composer').hidden"))

    def test_a_long_press_picks_nothing_on_a_page_that_is_gone(self):
        """The finger still rests when the pages change: the press picked the bottom corner of the page it began on."""
        page = self.open_viewer(PHONE)
        arrive = self.other_build(page, 5)
        page.evaluate("() => {window.addEventListener('pointerdown', () => {void %s;}, {once: true});}" % arrive)
        cdp = page.context.new_cdp_session(page)
        x, y = self.spot(page, 0.5, 0.3)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
        page.wait_for_function("document.querySelectorAll('.pg').length === 5 && LONG_PRESS === null")
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        settle(page)
        self.assertEqual(page.evaluate(BOXES), [0, 0])
        self.assertEqual(self.picks, [])
