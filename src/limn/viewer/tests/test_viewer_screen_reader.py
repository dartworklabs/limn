"""What the viewer gives a person who works by keyboard alone or listens to a screen reader (docs/handbook/viewer.md §설명과
접근성): the focus that stays where it was, and the words that are said once and are true.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_screen_reader.py
"""

import json
import unittest

from helpers_browser import BrowserBase

WIDE = {"viewport": {"width": 1440, "height": 900}}


class ScreenReaderBase(BrowserBase):
    """The browser base with a build that a test runs by hand, and an ear on the live regions."""

    def build(self, page, **state):
        """Answer the page's /api/build with `state` from now on."""
        self.state = {"seq": 0, "elapsed_s": 0, **state}
        if not getattr(self, "held", False):
            self.held = True
            page.route(
                "**/api/build?*",
                lambda route: route.fulfill(
                    status=200, headers={"content-type": "application/json"}, body=json.dumps(self.state)
                ),
            )
            page.route(
                "**/api/rebuild?*",
                lambda route: route.fulfill(
                    status=202, headers={"content-type": "application/json"}, body=json.dumps({"state": "running"})
                ),
            )

    def listen(self, page):
        """Keep every text a live region takes from now on in window.HEARD."""
        page.evaluate(
            """() => {
              window.HEARD = [];
              for (const region of document.querySelectorAll('[aria-live],[role=status],[role=alert]'))
                new MutationObserver(() => region.textContent.trim() && HEARD.push(region.textContent.trim()))
                  .observe(region, {childList: true, characterData: true, subtree: true});
            }"""
        )

    def heard(self, page):
        """What the live regions said since listen()."""
        return page.evaluate("HEARD")


class RebuildByKeyboard(ScreenReaderBase):
    """[PDF 재빌드] pressed with Enter on the desktop."""

    def test_the_rebuild_button_keeps_the_focus_while_the_build_runs(self):
        """The pressed button holds the focus from the press to the end of the build, says that it cannot be pressed
        meanwhile (aria-disabled), sends no second rebuild, and is free again when the build ends."""
        page = self.open(0, **WIDE)
        self.build(page, state="running", phase="latex")
        asked = []
        page.on("request", lambda request: "/api/rebuild" in request.url and asked.append(request.url))
        page.focus("#btn-rebuild")
        page.keyboard.press("Enter")
        page.wait_for_function("!document.querySelector('#build-chip').hidden")
        button = "document.querySelector('#btn-rebuild')"
        self.assertTrue(page.evaluate("document.activeElement===" + button))
        self.assertEqual(page.evaluate(button + ".getAttribute('aria-disabled')"), "true")
        page.keyboard.press("Enter")
        self.build(page, state="ok", unchanged=True)
        page.wait_for_function("document.querySelector('#build-chip').hidden")
        self.assertEqual(len(asked), 1)
        self.assertTrue(page.evaluate("document.activeElement===" + button))
        self.assertNotEqual(page.evaluate(button + ".getAttribute('aria-disabled')"), "true")

    def test_a_rebuild_is_said_when_it_starts(self):
        """The desktop's build chip is no live region, so the start of a build this tab asked for is said once, however
        often the build is looked at, in the screen's language; a build someone else started says nothing."""
        for lang, words in (("ko", "재빌드 중"), ("en", "Rebuilding…")):
            with self.subTest(lang=lang):
                self.held = False
                page = self.open(0, lang=lang, **WIDE)
                self.build(page, state="running", phase="latex")
                self.listen(page)
                page.evaluate("pollBuild()")
                self.assertNotIn(words, self.heard(page))
                self.build(page, state="ok")
                page.evaluate("pollBuild()")
                self.build(page, state="running", phase="latex")
                page.focus("#btn-rebuild")
                page.keyboard.press("Enter")
                page.wait_for_function("HEARD.length>0")
                page.evaluate("pollBuild().then(()=>pollBuild())")
                self.assertEqual(self.heard(page).count(words), 1)


if __name__ == "__main__":
    unittest.main()
