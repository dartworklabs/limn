"""Gestures on the PDF pages that never end as they began (docs/handbook/viewer.md §조작 한눈에).

A press on a page, or on a handle that moves an edge, is held between two events, and either can go missing. The release of a mouse button never comes when a
menu or a dialog of the system takes it (a Ctrl+click on macOS), another pointer can come down while a button is held,
and a build with another page count takes the pages from under the hand. What the gesture left - its box, its pick, its
place - must end with it: no box stands on a page that no selection owns, and nothing is picked where nobody drew.

The pages are the real three-page PDF of test_viewer_search over the in-process server, in Chromium.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_lost_gestures.py
"""

from limn.viewer.tests.test_viewer_search import (
    DESKTOP,
    PHONES,
    FiveDocsBase,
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
    """A mouse button whose release never came, and those that look like it."""

    def mouse(self, page):
        """mouse(kind, x, y, buttons, button): one mouse event at fractions (x, y) of page 1 with `buttons` held after
        it (1 left, 2 right); button names the one that goes down or up."""
        cdp = page.context.new_cdp_session(page)

        def send(kind, x, y, buttons, button="none"):
            """Dispatch the event through the browser's own input."""
            at_x, at_y = self.spot(page, x, y)
            cdp.send(
                "Input.dispatchMouseEvent",
                {"type": kind, "x": at_x, "y": at_y, "button": button, "buttons": buttons}
                | ({} if kind == "mouseMoved" else {"clickCount": 1}),
            )

        return send

    def test_a_mouse_that_moves_with_its_button_up_draws_no_more(self):
        """The release went to a menu of the system: the box being drawn goes at the next move, and the next drag
        makes the one selection."""
        page = self.open_viewer()
        mouse = self.mouse(page)
        mouse("mousePressed", 0.2, 0.5, 1, "left")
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

    def test_a_drag_goes_on_when_another_button_outlasts_the_left_one(self):
        """The right button goes down during a drag and the left one comes up first: the browser sends that release as
        a move, with the right button held. The drag is still in the hand, and ends where the last button comes up."""
        page = self.open_viewer()
        page.evaluate("window.addEventListener('contextmenu', event => event.preventDefault())")
        mouse = self.mouse(page)
        mouse("mousePressed", 0.1, 0.05, 1, "left")
        mouse("mouseMoved", 0.4, 0.1, 1)
        mouse("mousePressed", 0.4, 0.1, 3, "right")
        mouse("mouseReleased", 0.4, 0.1, 2, "left")
        mouse("mouseMoved", 0.8, 0.2, 2)
        self.assertEqual(page.evaluate(BOXES), [1, 1])
        mouse("mouseReleased", 0.8, 0.2, 0, "right")
        page.wait_for_function("!!COMPOSE.box")
        settle(page)
        self.assertEqual(page.evaluate(BOXES)[1], 0)
        self.assertEqual(len(self.picks), 1)

    def test_a_pointer_that_names_no_buttons_draws_on(self):
        """A pen, or a mouse a browser reports without its buttons, moves with none named from its press on: that is no
        sign of a release, and the drag makes its selection."""
        for kind in ("mouse", "pen"):
            with self.subTest(pointer=kind):
                page = self.open_viewer()
                page.evaluate("setSelectMode(true)")
                points = [self.spot(page, *at) for at in ((0.1, 0.05), (0.4, 0.1), (0.8, 0.2))]
                page.evaluate(
                    """([pointerType, [from, over, to]]) => {
                      const send = (type, [clientX, clientY]) => document.elementFromPoint(clientX, clientY).dispatchEvent(
                        new PointerEvent(type, {pointerType, pointerId: 41, isPrimary: true, buttons: 0, button: 0,
                          clientX, clientY, bubbles: true, cancelable: true}));
                      send('pointerdown', from); send('pointermove', over); send('pointermove', to);
                      window.__drawn = document.querySelectorAll('.pg .sel:not(.quoted)').length;
                      send('pointerup', to);}""",
                    [kind, points],
                )
                self.assertEqual(page.evaluate("window.__drawn"), 1)
                self.assertTrue(page.evaluate("!!COMPOSE.box"))
                settle(page)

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


# The document in front of what a handle resizes, its handle, and the length the handle sets.
HANDLES = (
    (DESKTOP, "#grip", "$('#right').getBoundingClientRect().width", (-60, 0)),
    (DESKTOP, "#outline-grip", "$('#outline').getBoundingClientRect().width", (60, 0)),
    (DESKTOP, "#split-grip", "$('#split').getBoundingClientRect().width", (-60, 0)),
    (
        {"viewport": {"width": 600, "height": 800}},
        "#sheet-grip",
        "$('#right').getBoundingClientRect().height",
        (0, -60),
    ),
)


def mouse_along(page, handle, by):
    """What sends one mouse event: its kind, how many times `by` (px) away from the handle's middle, and the buttons held."""
    cdp = page.context.new_cdp_session(page)
    box = page.locator(handle).bounding_box()
    at = (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)

    def mouse(kind, steps, buttons):
        """Send the event."""
        where = {"x": at[0] + by[0] * steps, "y": at[1] + by[1] * steps}
        # Chromium gives a move to the handle that captured the mouse only when it names the button.
        button = "left" if buttons or kind != "mouseMoved" else "none"
        clicks = {} if kind == "mouseMoved" else {"clickCount": 1}
        cdp.send("Input.dispatchMouseEvent", {"type": kind, "button": button, "buttons": buttons} | where | clicks)

    return mouse


class LostHandle(LostGesture, FiveDocsBase):
    """A handle whose release never came: the panel's, the outline's, the one between the panes and the sheet's."""

    def test_a_handle_lets_go_of_a_mouse_with_its_button_up(self):
        """The release went to a menu of the system: the edge stops following at the next move, and the press after it
        goes to what is under the mouse, not to the handle."""
        for device, handle, length, by in HANDLES:
            with self.subTest(handle=handle):
                page = self.open_viewer(device)
                if handle == "#split-grip":
                    page.click("#split-open")
                if handle == "#sheet-grip":
                    page.evaluate("setSide(true)")
                settle(page)
                mouse = mouse_along(page, handle, by)
                began = page.evaluate(length)
                mouse("mousePressed", 0, 1)
                mouse("mouseMoved", 1, 1)
                self.assertAlmostEqual(page.evaluate(length), began + 60, delta=2)
                mouse("mouseMoved", 1.5, 0)
                left = page.evaluate(length)
                self.assertFalse(page.evaluate("document.body.classList.contains('resizing')"))
                mouse("mouseMoved", 2, 0)
                self.assertEqual(page.evaluate(length), left)
                page.evaluate("""() => window.addEventListener('pointerdown', event => {
                  window.__hit = event.target === document.elementFromPoint(event.clientX, event.clientY);
                  event.stopPropagation();}, {capture: true, once: true})""")
                mouse("mousePressed", 2, 1)
                mouse("mouseReleased", 2, 0)
                self.assertTrue(page.evaluate("window.__hit"))
                page.context.close()


# The panel: open or not, and its width.
PANEL = "() => ({open: SIDE_OPEN, wide: Math.round($('#right').getBoundingClientRect().width)})"
# The sheet: open or not, and where its top stands.
SHEET = "() => ({open: SIDE_OPEN, top: Math.round($('#right').getBoundingClientRect().top)})"
LANDSCAPE = {"viewport": {"width": 841, "height": 673}, "has_touch": True, "is_mobile": True}


class HandleByTouch(LostGesture):
    """A finger on the panel's handle or on the sheet's, and what comes between its press and its release. The browser
    hands a move to the page with its next frame, after it has answered the test, so what a move did is waited for."""

    def fingers(self, page):
        """touch(kind, *points): one touch event with a finger on each of points, the first finger first."""
        cdp = page.context.new_cdp_session(page)

        def touch(kind, *points):
            """Dispatch the event through the browser's own input."""
            at = [{"x": x, "y": y, "id": number} for number, (x, y) in enumerate(points)]
            cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": at})

        return touch

    def middle(self, page, handle):
        """The middle of the handle, in the viewport."""
        box = page.locator(handle).bounding_box()
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    def test_a_second_finger_on_the_panels_handle_leaves_the_drag_to_the_first(self):
        """The hand that holds a fold touches the handle too: the panel follows the first finger on, and is not closed
        as by a tap when the two lift."""
        page = self.open_viewer(LANDSCAPE)
        page.evaluate("setSide(true)")
        settle(page)
        touch = self.fingers(page)
        x, y = self.middle(page, "#grip")
        began = page.evaluate(PANEL)["wide"]
        touch("touchStart", (x, y))
        touch("touchMove", (x - 40, y))
        touch("touchStart", (x - 40, y), (x - 40, y + 60))
        touch("touchMove", (x - 60, y), (x - 40, y + 60))
        page.wait_for_function("wide => Math.abs((%s)().wide - wide) <= 1" % PANEL, arg=began + 60)
        touch("touchEnd")
        settle(page)
        now = page.evaluate(PANEL)
        self.assertTrue(now["open"])
        self.assertAlmostEqual(now["wide"], began + 60, delta=1)

    def test_a_cancelled_drag_folds_again_the_sheet_it_unfolded(self):
        """The system takes the finger after it has pulled the folded sheet up: the sheet is folded, as it was."""
        page = self.open_viewer(PHONE)
        began = page.evaluate(SHEET)
        self.assertFalse(began["open"])
        touch = self.fingers(page)
        x, y = self.middle(page, "#sheet-grip")
        touch("touchStart", (x, y))
        touch("touchMove", (x, y - 80))
        touch("touchMove", (x, y - 240))
        page.wait_for_function("SIDE_OPEN")
        touch("touchCancel")
        settle(page)
        self.assertEqual(page.evaluate(SHEET), began)

    def test_a_cancelled_drag_gives_the_composer_its_height_back(self):
        """A note is being written and the sheet stands high for it: a drag of its handle, or a pull of what it holds,
        that the system takes leaves it that high."""
        for held in ("#sheet-grip", "#c-loc"):
            with self.subTest(held=held):
                page = self.open_viewer(PHONE)
                page.evaluate("setSelectMode(true)")
                start = self.spot(page, 0.1, 0.05)
                touch = self.fingers(page)
                touch("touchStart", start)
                touch("touchMove", self.spot(page, 0.5, 0.15))
                touch("touchMove", self.spot(page, 0.8, 0.2))
                touch("touchEnd")
                page.wait_for_function("!!COMPOSE.current")
                page.evaluate("setSide(true)")
                settle(page)
                began = page.evaluate(SHEET)
                self.assertTrue(page.evaluate("document.body.classList.contains('sheet-up')"))
                x, y = self.middle(page, held)
                touch("touchStart", (x, y))
                for step in range(1, 6):
                    touch("touchMove", (x, y + 24 * step))
                page.wait_for_function("top => (%s)().top > top" % SHEET, arg=began["top"] + 60)
                touch("touchCancel")
                settle(page)
                self.assertEqual(page.evaluate(SHEET), began)

    def test_a_drag_ends_with_the_layout_its_handle_belongs_to(self):
        """The phone turns under the finger that drags the sheet by its handle or pulls it down by what it holds, and the
        sheet is a panel beside the page: the release neither opens it nor keeps a height, or a fold, that nobody chose."""
        for held, way in (("#sheet-grip", -1), ("#right", 1)):
            with self.subTest(held=held):
                page = self.open_viewer(PHONE)
                page.evaluate("setSide(true)")
                settle(page)
                touch = self.fingers(page)
                x, y = self.middle(page, held)
                touch("touchStart", (x, y))
                touch("touchMove", (x, y + 15 * way))
                touch("touchMove", (x, y + 30 * way))
                page.wait_for_function("document.body.classList.contains('resizing')")
                page.set_viewport_size({"width": 841, "height": 673})
                page.wait_for_function("LAYOUT === LAYOUT_MODE.MID")
                settle(page)
                turned = page.evaluate(PANEL)
                touch("touchMove", (x, y + 40 * way))
                touch("touchEnd")
                settle(page)
                self.assertEqual(page.evaluate(PANEL), turned)
                self.assertFalse(page.evaluate("document.body.classList.contains('resizing')"))
                self.assertEqual(page.evaluate("[prefs().sheetF ?? null, prefs().midClosed ?? null]"), [None, None])

    def test_a_swipe_ends_with_the_overlay_it_would_dismiss(self):
        """The tablet turns under the finger that swipes the overlay panel away, and the panel stands beside the page,
        where no swipe closes it: the release leaves it open and remembers no fold."""
        page = self.open_viewer({**PHONE, "viewport": {"width": 841, "height": 673}})
        page.evaluate("setSide(true)")
        settle(page)
        self.assertTrue(page.evaluate("MID_OVERLAY && SIDE_OPEN"))
        touch = self.fingers(page)
        x, y = self.middle(page, "#pins")
        touch("touchStart", (x, y))
        for moved in (20, 60, 150):
            touch("touchMove", (x + moved, y))
        page.wait_for_function("document.body.classList.contains('side-swiping')")
        page.set_viewport_size({"width": 1000, "height": 800})
        page.wait_for_function("LAYOUT === LAYOUT_MODE.MID && !MID_OVERLAY")
        settle(page)
        turned = page.evaluate(PANEL)
        touch("touchMove", (x + 155, y))
        touch("touchEnd")
        page.wait_for_function("!/side-(swiping|settling)/.test(document.body.className)")
        settle(page)
        self.assertEqual(page.evaluate(PANEL), turned)
        self.assertTrue(page.evaluate("SIDE_OPEN"))
        self.assertIsNone(page.evaluate("prefs().midClosed ?? null"))
