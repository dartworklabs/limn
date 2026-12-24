"""The keys of the handles that move an edge (docs/handbook/viewer.md §패널 폭과 시트 높이).

An arrow, Home, End, Enter or Space on a focused handle sizes what it belongs to. The same key with Alt, Ctrl or ⌘ is
another key: Alt+← is the browser's Back, Ctrl+Home the top of the page. The handles took those too, so Back widened
the panel and went nowhere.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_handle_keys.py
"""

from limn.viewer.tests.test_viewer_search import DESKTOP, FiveDocsBase

from helpers_browser import settle

# Each handle: the window it is shown in, what shows it, the length it sets, and an arrow that makes that longer.
HANDLES = {
    "#grip": (DESKTOP, None, "$('#right').getBoundingClientRect().width", "ArrowLeft"),
    "#outline-grip": (DESKTOP, None, "$('#outline').getBoundingClientRect().width", "ArrowRight"),
    "#split-grip": (DESKTOP, "$('#split-open').click()", "$('#split').getBoundingClientRect().width", "ArrowLeft"),
    "#sheet-grip": (
        {"viewport": {"width": 600, "height": 800}},
        "setSide(true)",
        "$('#right').getBoundingClientRect().height",
        "ArrowUp",
    ),
}
# Presses a key with modifiers on the focused handle; whether the page took it (a synthetic key makes the browser do
# nothing, so Alt+← does not leave the page).
PRESS = """([key, held]) => !document.activeElement.dispatchEvent(
  new KeyboardEvent('keydown', {key, code: key, bubbles: true, cancelable: true, ...held}))"""


class HandleKeys(FiveDocsBase):
    """A handle with the focus."""

    def test_a_key_held_with_a_modifier_is_left_to_the_browser(self):
        """The length stays and the key is not taken; the key alone still sets the length."""
        for handle, (device, show, length, longer) in HANDLES.items():
            with self.subTest(handle=handle):
                page = self.view(device)
                if show:
                    page.evaluate("() => {%s;}" % show)
                settle(page)
                page.focus(handle)
                began = page.evaluate(length)
                for held in ("altKey", "ctrlKey", "metaKey"):
                    self.assertFalse(page.evaluate(PRESS, [longer, {held: True}]), held)
                    settle(page)
                    self.assertEqual(page.evaluate(length), began, held)
                self.assertTrue(page.evaluate(PRESS, [longer, {}]))
                settle(page)
                self.assertGreater(page.evaluate(length), began)
