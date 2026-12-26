"""Where a mark starts when a page leaves while TeX reads the marked text, on real builds of the three engines.

TeX tags what it makes as a page leaves with the line it is reading then, often the first line of the paragraph the next
page starts with, so `synctex view` answers that line with boxes of the page before it. The document here has pages of a
few printed lines, so that many of its paragraphs meet a page's end; where each prints is read independently of the code
under test, from pdftotext.

Run: uv run pytest -q src/limn/pins/location/tests/test_page_leaves_tex.py
"""

import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from limn.pins.location import mark_boxes, source

from helpers import needs_tex

PARAGRAPHS = 36


def paged_document(options: str) -> str:
    """PARAGRAPHS paragraphs of one to four source lines on pages of nine printed lines, a heading before every fifth.
    Paragraph k prints Startk first and Stopk last. `options` are the document class's."""
    out = ["\\documentclass[%s]{article}" % options, "\\setlength{\\textheight}{9\\baselineskip}", "\\begin{document}"]
    for k in range(1, PARAGRAPHS + 1):
        if k % 5 == 0:
            out += ["\\section{Part %d}" % (k // 5), ""]
        more = ["the words of a further source line that is long enough to break a printed one"] * (k % 4)
        out += ["Start%d opens a paragraph that says" % k, *more, "a little more before it ends at Stop%d" % k, ""]
    return "\n".join([*out, "\\end{document}", ""])


class PageLeavesTex(unittest.TestCase):
    """The mark of every paragraph of paged_document, against the places its words print at."""

    def marks_hold_their_own_text(self, engine: str, options: str) -> None:
        """Build the document with `engine` and the class `options`, and hold every paragraph's mark to its own words:
        it lies on the pages its first and last words print on and over both, and over no page number and no other
        paragraph's first or last word."""
        with tempfile.TemporaryDirectory() as tmp:
            tex = Path(tmp) / "d.tex"
            tex.write_text(paged_document(options), encoding="utf-8")
            subprocess.run(
                [engine, "-no-shell-escape", "-synctex=1", "-interaction=nonstopmode", tex.name],
                cwd=tmp,
                check=True,
                capture_output=True,
                timeout=300,
            )
            pdf, lines = tex.with_suffix(".pdf"), tex.read_text(encoding="utf-8").splitlines()
            report = subprocess.run(["pdftotext", "-bbox", str(pdf), "-"], capture_output=True, text=True, check=True)
            sheets = report.stdout.split("<page ")[1:]
            self.assertGreater(len(sheets), 5, "the document no longer meets many page ends")
            sizes = [tuple(map(float, re.findall(r'(?:width|height)="([\d.]+)"', sheet)[:2])) for sheet in sheets]
            told: dict[str, tuple[int, float, float]] = {}
            for page, sheet in enumerate(sheets, 1):
                words = source.WORD_BOX_RE.findall(sheet)
                foot = max(words, key=lambda word: float(word[1]))
                for x0, y0, x1, y1, word in words:
                    if (x0, y0, x1, y1, word) == foot or re.fullmatch(r"(?:Start|Stop)\d+", word):
                        name = "number of page %d" % page if (x0, y0, x1, y1, word) == foot else word
                        told[name] = (page, (float(x0) + float(x1)) / 2, (float(y0) + float(y1)) / 2)
            for k in range(1, PARAGRAPHS + 1):
                lo = next(n for n, line in enumerate(lines, 1) if line.startswith("Start%d " % k))
                hi = next(n for n, line in enumerate(lines, 1) if line.endswith("Stop%d" % k))
                own = {"Start%d" % k, "Stop%d" % k}
                with self.subTest(engine=engine, options=options, paragraph=k):
                    pieces = source.boxes_for_range(pdf, str(tex), lines, lines, lo, hi, sizes, mark_boxes.BOX_LIMIT)
                    self.assertEqual({page for page, _ in pieces}, {told[word][0] for word in own}, pieces)
                    held = {
                        word
                        for word, (page, x, y) in told.items()
                        for at, (left, top, wide, high) in pieces
                        if at == page
                        and left <= x / sizes[page - 1][0] <= left + wide
                        and top <= y / sizes[page - 1][1] <= top + high
                    }
                    self.assertEqual(held, own, pieces)

    @needs_tex("pdflatex", "synctex", "pdftotext")
    def test_a_paragraphs_mark_keeps_to_its_own_pages_in_pdftex(self):
        """The foot of the page before (its number) is not the start of a paragraph's mark."""
        for options in ("", "twocolumn"):
            self.marks_hold_their_own_text("pdflatex", options)

    @needs_tex("xelatex", "synctex", "pdftotext")
    def test_a_paragraphs_mark_keeps_to_its_own_pages_in_xetex(self):
        """The foot of the page before (its number) is not the start of a paragraph's mark."""
        for options in ("", "twocolumn"):
            self.marks_hold_their_own_text("xelatex", options)

    @needs_tex("lualatex", "synctex", "pdftotext")
    def test_a_paragraphs_mark_keeps_to_its_own_pages_in_luatex(self):
        """LuaTeX tags a kern inside every printed line of the page that leaves: none of those lines is the mark's."""
        for options in ("", "twocolumn"):
            self.marks_hold_their_own_text("lualatex", options)
