"""The marks of neighbouring lines on real builds of tightly and loosely set text: no mark reaches into the next one.

Run: uv run pytest -q src/limn/pins/location/tests/test_mark_padding_tex.py
"""

import subprocess
import tempfile
import unittest
from pathlib import Path

from limn.pins.location import mark_boxes, source

from helpers import needs_tex

LINES = 24
WORDS = "Line %d of the list says why a mark must stop"


class MarkPaddingTex(unittest.TestCase):
    """One-line paragraphs one under another, each marked as a pin of its own."""

    def marks(self, stretch: str) -> list[tuple[float, float]]:
        """The top and bottom of each line's mark (fractions of the page), top to bottom, at line spacing
        `stretch`."""
        with tempfile.TemporaryDirectory() as tmp:
            tex = Path(tmp) / "d.tex"
            body = "\n\n".join(WORDS % number for number in range(LINES))
            tex.write_text(
                "\\documentclass{article}\n\\linespread{%s}\n\\begin{document}\n%s\n\\end{document}\n"
                % (stretch, body),
                encoding="utf-8",
            )
            subprocess.run(
                ["pdflatex", "-no-shell-escape", "-synctex=1", "-interaction=nonstopmode", tex.name],
                cwd=tmp,
                check=True,
                capture_output=True,
                timeout=300,
            )
            lines = tex.read_text(encoding="utf-8").splitlines()
            found = []
            for number, line in enumerate(lines, 1):
                if line.startswith("Line"):
                    pieces = source.boxes_for_range(
                        tex.with_suffix(".pdf"),
                        str(tex),
                        lines,
                        lines,
                        number,
                        number,
                        [(612.0, 792.0)],
                        mark_boxes.BOX_LIMIT,
                    )
                    self.assertEqual(len(pieces), 1, line)
                    _, (_, top, _, high) = pieces[0]
                    found.append((top, top + high))
            self.assertEqual(len(found), LINES)
            return found

    @needs_tex("pdflatex", "synctex")
    def test_no_mark_reaches_into_the_next_lines(self):
        """In tightly set text a lone line's padding was wider than half the blank, and each mark overlapped the next."""
        for stretch in ("0.85", "1", "1.8"):
            with self.subTest(stretch=stretch):
                marks = self.marks(stretch)
                overlaps = [
                    round((above[1] - below[0]) * 792, 2)
                    for above, below in zip(marks, marks[1:], strict=False)
                    if above[1] - below[0] > 1e-9
                ]
                self.assertEqual(overlaps, [])


if __name__ == "__main__":
    unittest.main()
