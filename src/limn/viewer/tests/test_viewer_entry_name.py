"""How the viewer names a bibliography entry (docs/handbook/viewer.md §패널 정리): 'refs.bib · Kim2024' in the composer
and on the pin's card, and the lines wherever a place is not exactly one entry.

Run: uv run pytest -q src/limn/viewer/tests/test_viewer_entry_name.py
"""

import json
import shutil
import unittest

from helpers import extract_js_fn, run_node

NAMES = ("lineRange", "entryKey", "placeName")


class EntryName(unittest.TestCase):
    """placeName and locText, run as the page has them."""

    def setUp(self):
        """The functions run in node."""
        if not shutil.which("node"):
            self.skipTest("node not available")

    def ask(self, expression, *names):
        """The value of a JavaScript expression with the page's functions of those names in scope."""
        source = "\n".join(extract_js_fn(name) for name in (*NAMES, *names))
        return json.loads(run_node(source + "\nconsole.log(JSON.stringify(%s));" % expression))

    def test_an_entry_is_named_by_its_key_and_every_other_range_by_its_lines(self):
        """The composer names what the pick found (via bib) while its lines are one entry: a range moved to two entries or
        into one, a text that is missing, and lines of a .bib that no pick found are named by their lines."""
        cases = [
            ("bib", 8, 14, "    8  @article{Kim2024,\n    9    year = 2024,\n   14  }", "refs.bib · Kim2024"),
            ("bib", 8, 14, "    8  @InProceedings( kim:2024/a ,", "refs.bib · kim:2024/a"),
            ("bib", 8, 8, "    8  @misc{Kim2024}", "refs.bib · Kim2024"),
            ("bib", 8, 20, "    8  @article{Kim2024,\n    9  }\n   10  @book{Lee,\n   11  }", "refs.bib L8-L20"),
            ("bib", 9, 14, "    9    year = 2024,\n   10  @book{Lee,", "refs.bib L9-L14"),
            ("bib", 9, 9, "    9    note = {a@b{c}},", "refs.bib L9"),
            ("bib", 8, 14, None, "refs.bib L8-L14"),
            (None, 8, 8, "    8  @article{Kim2024,", "refs.bib L8"),
            ("text", 8, 14, "    8  @article{Kim2024,", "refs.bib L8-L14"),
        ]
        picks = [
            {"name": "refs.bib", "via": via, "lo": lo, "hi": hi, "snippet": text} for via, lo, hi, text, _ in cases
        ]
        self.assertEqual(self.ask("%s.map(placeName)" % json.dumps(picks)), [case[4] for case in cases])

    def test_a_card_names_the_entry_and_copies_the_lines(self):
        """The card of a pin on an entry says its file and key where another card says its lines. What it copies stays
        `file L8-L14`, the form an agent reads. A person who sets the lines by hand takes the pin's via, and the card
        says the lines."""
        pin = {"file": "/ms/refs.bib", "lo": 8, "hi": 14, "via": "bib", "anchor": {"head": "@article{Kim2024,"}}
        by_hand = {k: v for k, v in pin.items() if k != "via"}
        tex = {"file": "/ms/main.tex", "name": "main.tex", "lo": 8, "hi": 14, "via": "synctex", "anchor": None}
        asked = "(()=>%s.map(p=>[locText(p),locCopy(p)]))()" % json.dumps([pin, by_hand, tex])
        self.assertEqual(
            self.ask(asked, "pinFileName", "locText", "locCopy", "isRegion"),
            [
                ["refs.bib · Kim2024", "refs.bib L8-L14"],
                ["L8-L14", "refs.bib L8-L14"],
                ["L8-L14", "main.tex L8-L14"],
            ],
        )
