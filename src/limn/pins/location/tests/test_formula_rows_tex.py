"""A drag on one row of a display that TeX reads whole before it sets any of it, on a real build.

amsmath reads an align to its last line and only then sets its rows, so SyncTeX names that line, the \\end{align}, for
each of them. A drag on a row has to be answered with a range that holds the row, and never with the \\end alone; and the
mark of a row is no box of another text.

Run: uv run pytest -q src/limn/pins/location/tests/test_formula_rows_tex.py
"""

import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from limn.builds import document_store
from limn.builds.values import BuildOk
from limn.pins.location import mark_boxes, source

from helpers import Base, needs_tex, pick, ps

ROWS = 20


def rows_of_signs() -> str:
    """An article with a page of paragraphs, and an align below them that runs over the page's end. Row k prints the number
    1000 + k, and signs that every row has."""
    rows = [
        "x_{%d} &= \\frac{\\alpha}{3} + \\frac{\\beta}{5} + %d \\\\" % (k % 7, 1000 + k) for k in range(1, ROWS + 1)
    ]
    rows[-1] = rows[-1].removesuffix(" \\\\")
    head = ["\\documentclass{article}", "\\usepackage{amsmath}", "\\allowdisplaybreaks", "\\begin{document}"]
    above = [part for k in range(30) for part in ("Wall %d keeps its heat." % k, "")]
    display = [*above, "The balance of each wall is this.", "\\begin{align*}", *rows, "\\end{align*}"]
    return "\n".join([*head, *display, "It holds.", "\\end{document}", ""])


class RowsOfADisplay(Base):
    """Drags on the rows of an align that runs over a page's end."""

    def answers(self, text: str, box: tuple[float, float, float, float]) -> list[tuple[int, dict[str, Any]]]:
        """Builds text, and drags `box`, told from the left top corner of the printed number, on every other row of its
        align, whichever page it stands on: the line the row is written on, with the answer."""
        self.main.write_text(text, encoding="utf-8")
        doc = ps.APP.docs[0]
        self.assertIsInstance(ps.APP.build_requests.build_all(doc, force=True), BuildOk)
        build = document_store.cur_pages(doc).name
        context = ps.APP.location_service.context()
        pdf = context.builds.publication(doc, build, context.state).pdf
        above = text.split("\n").index("\\begin{align*}") + 1
        found: list[tuple[int, dict[str, Any]]] = []
        for page in (1, 2):
            for word in source.PageWordsCache().read(pdf, page, None):
                if word.text.isdigit() and int(word.text) > 1000 and int(word.text) % 2 == 0:
                    x0, y0, x1, y1 = box
                    corners = {"x0": word.left + x0, "y0": word.top + y0, "x1": word.left + x1, "y1": word.top + y1}
                    asked = {"page": page, **corners, "pdf_build": build}
                    found.append((above + int(word.text) - 1000, pick(asked)))
        self.assertEqual(len(found), ROWS // 2)
        return found

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_a_drag_on_a_row_is_on_the_line_of_the_row(self):
        """On its number, and on its signs, which every row has. The rows on the page that was put out as the display ended
        name the line it was put out at, as a foot does, and only their order tells them apart."""
        for shape, box in (("number", (-1.0, -0.5, 21.0, 9.5)), ("signs", (-50.0, -6.0, -12.0, 15.0))):
            for line, answer in self.answers(rows_of_signs(), box):
                with self.subTest(shape=shape, line=line):
                    self.assertEqual((answer["raw_lo"], answer["raw_hi"], answer["warn"]), (line, line, ""))

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_a_drag_on_what_a_macro_prints_in_a_row_is_not_on_the_end_of_the_display(self):
        """SyncTeX names the \\end{align} for the row, which is the text of no macro: the row calls it."""
        head = ["\\documentclass{article}", "\\usepackage{amsmath}", "\\newcommand{\\mean}{\\Omega\\Psi}"]
        rows = ["\\mean &= %d \\\\" % (1000 + k) for k in range(1, ROWS)] + ["\\mean &= %d" % (1000 + ROWS)]
        body = ["\\begin{document}", "The walls.", "\\begin{align*}", *rows, "\\end{align*}", "\\end{document}", ""]
        for line, answer in self.answers("\n".join([*head, *body]), (-32.0, 0.0, -14.0, 9.0)):
            with self.subTest(line=line):
                self.assertEqual((answer["raw_lo"], answer["raw_hi"], answer["warn"]), (line, line, ""))


class MarksOfRows(unittest.TestCase):
    """Where the marks of the lines of a display are drawn."""

    @needs_tex("pdflatex", "synctex")
    def test_a_row_is_not_marked_on_the_paragraph_above_the_display(self):
        """`synctex view` answers a line that no record names with what the nearest line that has one prints, for the first
        rows of an align the paragraph above it. The align is marked where it stands, one of its rows nowhere, and the one
        line of an equation where the equation stands."""
        rows = ["x_{%d} &= \\alpha + %d \\\\" % (k, k) for k in range(1, 7)] + ["x_7 &= \\beta"]
        head = ["\\documentclass{article}", "\\usepackage{amsmath}", "\\begin{document}", "The walls keep their heat."]
        lines = [*head, "\\begin{align}", *rows, "\\end{align}", "It holds.", "", "The other wall."]
        lines += ["\\begin{equation}", "y = \\gamma + 1", "\\end{equation}", "\\end{document}"]
        with tempfile.TemporaryDirectory() as tmp:
            tex = Path(tmp) / "d.tex"
            tex.write_text("\n".join(lines) + "\n", encoding="utf-8")
            command = ["pdflatex", "-no-shell-escape", "-synctex=1", "-interaction=nonstopmode", tex.name]
            subprocess.run(command, cwd=tmp, check=True, capture_output=True, timeout=300)

            def mark(lo: int, hi: int) -> list[tuple[float, float]]:
                """The top and the bottom of each piece of the mark of lines lo..hi, in fractions of the page."""
                limit, sizes = mark_boxes.BOX_LIMIT, [(612.0, 792.0)]
                pieces = source.boxes_for_range(tex.with_suffix(".pdf"), str(tex), lines, lines, lo, hi, sizes, limit)
                return [(top, top + high) for _, (_, top, _, high) in pieces]

            first, last = lines.index("\\begin{align}") + 1, lines.index("\\end{align}") + 1
            ((_, above),), ((below, _),) = mark(first - 1, first - 1), mark(last + 1, last + 1)
            for row in range(first + 1, last):
                with self.subTest(row=row):
                    self.assertEqual(mark(row, row), [])
            ((top, bottom),) = mark(first, last)
            self.assertTrue(above <= top + 1e-9 and bottom <= below + 1e-9, (above, top, bottom, below))
            one = lines.index("y = \\gamma + 1") + 1
            self.assertEqual(mark(one, one), mark(one - 1, one + 1))
            self.assertEqual(len(mark(one, one)), 1)
