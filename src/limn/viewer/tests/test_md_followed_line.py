"""Where the line at the top of the document area stands in a newer version of its source (js/markdown/rules-location.ts
followedLine, docs/handbook/viewer.md §Markdown 화면).

The served function runs under node. What the reader sees of it - the text at the top of the area staying there when the
document is drawn again - is in test_viewer_markdown.py (ReadingPlaceOnRedraw).

Run: uv run pytest -q src/limn/viewer/tests/test_md_followed_line.py
"""

import json
import shutil
import unittest

from helpers import extract_js_fn, run_node

# name -> (the source before, the source after, {line before: line after}); a source is its lines, a letter or word each.
CASES = {
    "added above": ("a b c d", "x y a b c d", {1: 3, 3: 5, 4: 6}),
    "removed above": ("a b c d", "c d", {3: 1, 4: 2}),
    "added below": ("a b c d", "a b c x d", {2: 2, 4: 5}),
    "added above and below": ("a b c", "x a b y c", {1: 2, 2: 3, 3: 5}),
    "the line itself edited, others added above": ("a b c d", "x y a b C d", {3: 5}),
    "the line removed": ("a b c d e", "a b d e", {3: 2, 4: 3}),
    "the first line removed": ("a b c", "b c", {1: 1}),
    "a run removed around the line": ("a b c d e f", "x a b f", {4: 3, 5: 3}),
    "two parts traded": ("a b c d e f", "d e f a b c", {2: 5, 5: 2}),
    "text that stands more than once": (
        "f { x } g { y } end",
        "new f { x } new g { y } last end",
        {2: 3, 4: 5, 6: 8, 8: 10},
    ),
    "all of it rewritten": ("a b c d", "p q r s t", {3: 3}),
    "rewritten and shorter": ("a b c d", "p q", {1: 1, 4: 2}),
    "nothing changed": ("a b a b", "a b a b", {1: 1, 4: 4}),
}


@unittest.skipUnless(shutil.which("node"), "node runs the viewer's own functions")
class FollowedLine(unittest.TestCase):
    """followedLine on small sources."""

    def test_the_line_is_followed_to_its_text(self):
        """A line whose text is still in the source is followed there, also past text added in several places or a part
        that moved; a line that was edited keeps its place between its neighbours; a removed line gives the one kept
        before it; a rewritten source keeps the number, within its lines."""
        calls = [
            (name, before.split(), after.split(), line, want)
            for name, (before, after, lines) in CASES.items()
            for line, want in lines.items()
        ]
        code = "\n".join(extract_js_fn(name) for name in ("sharedEnds", "singlePlaces", "followedLine"))
        got = json.loads(
            run_node(
                code + "\nconsole.log(JSON.stringify(%s.map(c=>followedLine(c[1],c[2],c[3]))));" % json.dumps(calls)
            )
        )
        for (name, _before, _after, line, want), answer in zip(calls, got, strict=True):
            with self.subTest(name=name, line=line):
                self.assertEqual(answer, want)
