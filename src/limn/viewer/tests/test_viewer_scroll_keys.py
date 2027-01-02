"""The keys that scroll a document, pressed where the browser has nothing to scroll by them (docs/handbook/viewer.md
§문서의 스크롤 키).

A browser gives a scroll key to what has the focus, else to what was pressed last (not Firefox), else to the window. The
window does not scroll in the viewer, so no key moved a document that had just been opened or been chosen by its tab. The
flows run in the three engines: whether a focus given inside the keydown gets that key's own scroll is the engine's.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_scroll_keys.py
"""

from helpers_browser import BrowserBase, settle

SCROLL = "()=>document.querySelector('#left').scrollTop"
FOCUS = "()=>document.activeElement===document.body?'':document.activeElement.id||document.activeElement.className"


class ScrollKeys:
    """The rule on the manuscript, for one engine at a time."""

    def read(self, **options):
        """The manuscript just opened, with more pages than the area shows and the focus on nothing."""
        page = self.open(0, viewport={"width": 1400, "height": 800}, **options)
        settle(page)
        self.assertGreater(page.evaluate("(l=>l.scrollHeight-l.clientHeight)(document.querySelector('#left'))"), 800)
        self.assertEqual(page.evaluate(FOCUS), "")
        return page

    def moved(self, page, key):
        """How far a key moved the pages once they rest."""
        before = page.evaluate(SCROLL)
        # WebKit on macOS starts no scroll for a key that is released in the same instant.
        page.keyboard.press(key, delay=30)
        rest = "()=>{const l=document.querySelector('#left'),w=window.__r||(window.__r={t:-1,n:0});if(l.scrollTop===w.t)w.n++;else{w.t=l.scrollTop;w.n=0;}if(w.n<12)return false;window.__r=null;return true;}"
        page.wait_for_function(rest, timeout=5000)
        return page.evaluate(SCROLL) - before

    def test_each_scroll_key_moves_a_document_that_was_just_opened(self):
        """PageDown, PageUp, Space, Shift+Space, the arrows, End and Home, each from the browser's own step. The area has the
        focus then, as no stop of the Tab order and without a ring; it takes no attribute with it once the focus leaves."""
        page = self.read()
        self.assertGreater(self.moved(page, "PageDown"), 300)
        self.assertEqual(page.evaluate(FOCUS), "left")
        self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('#left')).outlineStyle"), "none")
        page.evaluate("document.activeElement.blur()")
        self.assertFalse(page.evaluate("document.querySelector('#left').hasAttribute('tabindex')"))
        for key, sign in (
            ("PageUp", -1),
            ("Space", 1),
            ("Shift+Space", -1),
            ("ArrowDown", 1),
            ("ArrowUp", -1),
            ("End", 1),
            ("Home", -1),
        ):
            with self.subTest(key=key):
                page.evaluate("document.activeElement.blur()")
                self.assertGreater(self.moved(page, key) * sign, 10)

    def test_a_scroll_key_after_a_press_on_the_pages_or_a_bars_button_moves_the_document(self):
        """A press beside the page leaves the focus on nothing; one on the view switch leaves it on that button, which has no
        use for the key. Space presses the button and scrolls nothing."""
        page = self.read()
        area = page.locator("#left").bounding_box()
        page.mouse.click(area["x"] + area["width"] / 2, area["y"] + 4)
        self.assertGreater(self.moved(page, "PageDown"), 300)
        page.click("#view-manuscript")
        page.locator("#view-manuscript").focus()
        self.assertEqual(self.moved(page, "Space"), 0)
        self.assertEqual(page.evaluate(FOCUS), "view-manuscript")
        self.assertGreater(self.moved(page, "PageDown"), 100)
        self.assertEqual(page.evaluate(FOCUS), "left")

    def test_a_key_pressed_on_a_bars_button_is_the_persons_hand_on_the_pages(self):
        """The pages it moves are not taken for a jump gliding (which would refuse a verdict key pressed on the way), and an
        outline entry picked but not reached yet is let go, as by a wheel over the pages."""
        page = self.read()
        page.evaluate(
            "()=>{window.GLIDES=[];document.querySelector('#left').addEventListener('scroll',()=>GLIDES.push(isAutoScrolling()));"
            "OUTLINE_PINNED={index:0,page:META.pages.length,reached:false};}"
        )
        hand = page.evaluate("HAND_SCROLL_AT")
        page.focus("#section-page")
        self.assertGreater(self.moved(page, "ArrowDown"), 10)
        self.assertEqual(set(page.evaluate("GLIDES")), {False})
        self.assertGreater(page.evaluate("HAND_SCROLL_AT"), hand)
        self.assertIsNone(page.evaluate("OUTLINE_PINNED"))

    def test_a_key_that_is_something_elses_leaves_the_document_where_it_is(self):
        """In a text field, over an open dialog whose text was pressed, and with a modifier."""
        page = self.read()
        page.focus("#outline-search")
        self.assertEqual(self.moved(page, "PageDown"), 0)
        page.evaluate("document.activeElement.blur()")
        self.assertEqual(self.moved(page, "Shift+PageDown"), 0)
        page.evaluate("document.querySelector('#help').showModal(); document.activeElement.blur()")
        self.assertEqual(self.moved(page, "PageDown"), 0)
        page.evaluate("document.querySelector('#help').close(); document.activeElement.blur()")
        self.assertGreater(self.moved(page, "PageDown"), 300)

    def test_a_press_in_another_scroller_keeps_the_keys_there(self):
        """The pin panel with more than it shows: after a press on its plain text the keys are its own - the browser scrolls it,
        or nothing in Firefox - and the document stays."""
        page = self.read()
        page.evaluate(
            "()=>{const s=document.createElement('p');s.id='tall';s.style.cssText='height:3000px;user-select:none';s.textContent='긴 목록';"
            "[...document.querySelectorAll('#right *')].find(e=>/auto|scroll/.test(getComputedStyle(e).overflowY)&&e.clientHeight>200).prepend(s);}"
        )
        page.click("#tall", position={"x": 20, "y": 20})
        self.assertEqual(page.evaluate(FOCUS), "")
        self.assertEqual(self.moved(page, "PageDown"), 0)


class ChromiumScrollKeys(ScrollKeys, BrowserBase):
    """The rule in Chromium."""


class FirefoxScrollKeys(ScrollKeys, BrowserBase):
    """The rule in Playwright's bundled desktop Firefox."""

    BROWSER_ENGINE = "firefox"


class WebKitScrollKeys(ScrollKeys, BrowserBase):
    """The rule in Playwright's bundled desktop WebKit."""

    BROWSER_ENGINE = "webkit"
