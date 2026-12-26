"""The mark of a whole float whose \\begin or \\end line also holds commands that print nothing, on real builds.

`synctex view` answers such a line, which has no box, with the text that stands where the float stands in the source:
often a paragraph of the page before the one the float prints on. Where the float prints is read independently of the
code under test, from pdftotext.

Run: uv run pytest -q src/limn/pins/location/tests/test_float_marks_tex.py
"""

import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from limn.pins.location import mark_boxes, source

from helpers import needs_tex

# The first and last line of each float.
ENDS = (
    ("\\begin{figure}[t]", "\\end{figure}"),
    ("\\begin{figure}[t]\\centering", "\\end{figure}"),
    ("\\begin{table}[t]\\centering\\small", "\\end{table}"),
    ("\\begin{table}[t] \\footnotesize\\setlength{\\tabcolsep}{4pt}", "\\label{tab:a}\\end{table}"),
    ("\\begin{figure}[t]\\vspace{-2mm}\\centering", "\\vspace{-2mm}\\end{figure}"),
    ("\\begin{figure}[t]", "\\label{fig:b}\\end{figure}"),
)


# A paragraph whose last printed line is one word. SyncTeX records nothing of that line for the source line it is
# written on, only for the blank line that ends the paragraph, and answers the \\begin of a float below with it.
PROSE = (
    "Text 1 of the prose that runs on for a while and fills two printed lines of the prose at",
    "least, since a float that opens after it goes to a page of its own, as all prose.",
    "",
)


def floats_document() -> tuple[list[str], list[tuple[int, int]]]:
    """The source lines of a document with one float of each of ENDS between paragraphs, and each float's first and last
    line. Float k has the caption word Captionk; every printed line of a paragraph holds the word prose, and stands 3 cm
    from the nearest float, farther than a mark's padding."""
    lines = ["\\documentclass{article}", "\\setlength{\\textfloatsep}{3cm}", "\\setlength{\\floatsep}{3cm}"]
    lines.append("\\begin{document}")
    ranges: list[tuple[int, int]] = []
    for k, (begin, end) in enumerate(ENDS, 1):
        for _ in range(4):
            lines += PROSE
        ranges.append((len(lines) + 1, len(lines) + 4))
        lines += [begin, "\\rule{4cm}{3cm}", "\\caption{Caption%d}" % k, end, ""]
    return [*lines, "\\end{document}", ""], ranges


class FloatMarksTex(unittest.TestCase):
    """The mark of each float of floats_document, against the words the build prints."""

    def marks_keep_to_their_float(self, engine: str) -> None:
        """Build the document with `engine`: each float's mark is one piece that holds its own caption and no prose."""
        lines, ranges = floats_document()
        with tempfile.TemporaryDirectory() as tmp:
            tex = Path(tmp) / "d.tex"
            tex.write_text("\n".join(lines), encoding="utf-8")
            subprocess.run(
                [engine, "-no-shell-escape", "-synctex=1", "-interaction=nonstopmode", tex.name],
                cwd=tmp,
                check=True,
                capture_output=True,
                timeout=300,
            )
            pdf = tex.with_suffix(".pdf")
            report = subprocess.run(["pdftotext", "-bbox", str(pdf), "-"], capture_output=True, text=True, check=True)
            sheets = report.stdout.split("<page ")[1:]
            sizes = [tuple(map(float, re.findall(r'(?:width|height)="([\d.]+)"', sheet)[:2])) for sheet in sheets]
            for k, (lo, hi) in enumerate(ranges, 1):
                with self.subTest(engine=engine, ends=ENDS[k - 1]):
                    pieces = source.boxes_for_range(pdf, str(tex), lines, lines, lo, hi, sizes, mark_boxes.BOX_LIMIT)
                    self.assertEqual(len(pieces), 1, pieces)
                    page, (left, top, wide, high) = pieces[0]
                    width, height = sizes[page - 1]
                    held = {
                        word
                        for x0, y0, x1, y1, word in source.WORD_BOX_RE.findall(sheets[page - 1])
                        if left <= (float(x0) + float(x1)) / 2 / width <= left + wide
                        and top <= (float(y0) + float(y1)) / 2 / height <= top + high
                    }
                    self.assertIn("Caption%d" % k, held)
                    self.assertFalse({word for word in held if word.startswith("prose")}, pieces)

    @needs_tex("pdflatex", "synctex", "pdftotext")
    def test_a_floats_mark_keeps_to_the_float_in_pdftex(self):
        """No paragraph around the float is in its mark, whatever prints nothing beside its \\begin or \\end."""
        self.marks_keep_to_their_float("pdflatex")

    @needs_tex("lualatex", "synctex", "pdftotext")
    def test_a_floats_mark_keeps_to_the_float_in_luatex(self):
        """The same with LuaTeX, whose answers for a line without a box differ."""
        self.marks_keep_to_their_float("lualatex")
