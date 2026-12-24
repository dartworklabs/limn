"""The page's shortcuts while a modal dialog is open (docs/handbook/viewer.md §여러 문서 전환 **키보드**).

A dialog (help, the Trash, [더보기]) covers the page, which takes no press behind it. The shortcuts that hide the
marks, search and judge kept off it, but those of the documents, the pin panel and the zoom acted behind the dialog: the
reader closed the help and stood in another document, or with the panel gone, and Ctrl+= enlarged the covered page
instead of the text being read.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_dialog_keys.py
"""

from limn.viewer.tests.test_viewer_search import DESKTOP, FiveDocsBase

from helpers_browser import settle

# What the shortcuts change: the document, the pin panel and the scale of the pages.
STATE = "() => [DOC, SIDE_OPEN, PAGE_SCALE]"
# What opens each dialog.
DIALOGS = {"#help": "openHelp()", "#trash": "openTrash()", "#more": "openMore()"}
# Each shortcut as the page receives it.
SHORTCUTS = {
    "the next document": {"key": "PageDown", "code": "PageDown", "ctrlKey": True},
    "a document by its number": {"key": "2", "code": "Digit2", "altKey": True},
    "the pin panel": {"key": "\\", "code": "Backslash", "ctrlKey": True},
    "a larger page": {"key": "=", "code": "Equal", "ctrlKey": True},
}
# Presses a key where the focus is; whether the page took it from the browser.
PRESS = """key => !(document.activeElement || document.body).dispatchEvent(
  new KeyboardEvent('keydown', {bubbles: true, cancelable: true, ...key}))"""


class KeysBehindADialog(FiveDocsBase):
    """A shortcut of the page pressed while a dialog is open."""

    def test_a_shortcut_does_nothing_behind_an_open_dialog(self):
        """The document, the panel and the scale stay as they were and the key is left to the browser; once the dialog is
        closed the same key works."""
        for dialog, show in DIALOGS.items():
            for name, key in SHORTCUTS.items():
                with self.subTest(dialog=dialog, shortcut=name):
                    page = self.view(DESKTOP)
                    page.evaluate("() => {%s;}" % show)
                    page.wait_for_selector(dialog + "[open]")
                    settle(page)
                    began = page.evaluate(STATE)
                    self.assertFalse(page.evaluate(PRESS, key))
                    settle(page)
                    self.assertEqual(page.evaluate(STATE), began)
                    page.evaluate("d => document.querySelector(d).close()", dialog)
                    self.assertTrue(page.evaluate(PRESS, key))
                    page.wait_for_function(
                        "began => {const now = [DOC, SIDE_OPEN, PAGE_SCALE];"
                        " return now.some((value, i) => value !== began[i]);}",
                        arg=began,
                    )

    def test_a_shortcut_does_nothing_in_an_input_field(self):
        """In a text field the same keys are the field's and the browser's: nothing on the page changes."""
        page = self.view(DESKTOP)
        page.focus("#search-q")
        settle(page)
        began = page.evaluate(STATE)
        for name, key in SHORTCUTS.items():
            with self.subTest(shortcut=name):
                self.assertFalse(page.evaluate(PRESS, key))
                settle(page)
                self.assertEqual(page.evaluate(STATE), began)
