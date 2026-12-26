"""The mark of a line inside a beamer frame, on a real build: every overlay that prints it, over its words alone.

beamer reads a frame whole and TeX tags all of it with the line of \\end{frame}, so `synctex view` answers a line inside
with the head or the foot of another page. Where each word prints is read independently of the code under test, from
pdftotext: every word of the deck stands in it once.

Run: uv run pytest -q src/limn/pins/location/tests/test_slide_marks_tex.py
"""

import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from limn.pins.location import source
from limn.pins.location.resolve import range_boxes
from limn.runtime.documents import Doc, RunPaths

from helpers import needs_tex, needs_tex_files

DECK = r"""\documentclass{beamer}
\usetheme{Madrid}
\begin{document}
\section{Overture}
\begin{frame}{Harbour}
  Marigold opens the frame.
\end{frame}
\begin{frame}[label=steps]{Lanterns}
  Juniper leads every step.
  \begin{itemize}
    \item<2-> Saffron comes second,
      and Tamarind goes on.
    \item<3-> Wisteria comes third.
  \end{itemize}
  \input{part}
\end{frame}
\begin{frame}{Quarry}
  \begin{enumerate}
    \item<1-> Obsidian \item<2-> Feldspar \item<3-> Gneiss \item<4-> Basalt
    \item<5-> Marble \item<6-> Pumice \item<7-> Schist \item<8-> Slate
    \item<9-> Dolomite \item<10-> Travertine
  \end{enumerate}
\end{frame}
\againframe<3>{steps}
\end{document}
"""
PART = "Cardamom stands in a file of its own.\n"


class SlideMarksTex(unittest.TestCase):
    """The marks of the lines of DECK."""

    @needs_tex("pdflatex", "synctex", "pdftotext")
    def test_a_line_of_a_frame_is_marked_on_every_overlay_that_prints_it(self):
        """The bullet of the second overlay from there on, the line under all of them, a line that prints on ten overlays, and
        a frame shown again: a mark on each page that prints the line's word, around it and no word of another line."""
        needs_tex_files(self, "beamer.cls")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src, state = root / "ms", root / "state"
            src.mkdir()
            doc = Doc("d", "D", "tex", src, src / "main.tex", paths=RunPaths(src, src / "main.tex", state), root=False)
            doc.build.mkdir(parents=True)
            read = {src / "main.tex": DECK.splitlines(), src / "part.tex": PART.splitlines()}
            for folder in (src, doc.build):
                (folder / "main.tex").write_text(DECK, encoding="utf-8")
                (folder / "part.tex").write_text(PART, encoding="utf-8")
            subprocess.run(
                ["pdflatex", "-no-shell-escape", "-synctex=1", "-interaction=nonstopmode", "main.tex"],
                cwd=doc.build,
                check=True,
                capture_output=True,
                timeout=300,
            )
            pdf = doc.build / "main.pdf"
            report = subprocess.run(["pdftotext", "-bbox", str(pdf), "-"], capture_output=True, text=True, check=True)
            sheets = report.stdout.split("<page ")[1:]
            sizes = [tuple(map(float, re.findall(r'(?:width|height)="([\d.]+)"', sheet)[:2])) for sheet in sheets]
            words = [
                (page, (float(x0) + float(x1)) / 2, (float(y0) + float(y1)) / 2, word)
                for page, sheet in enumerate(sheets, 1)
                for x0, y0, x1, y1, word in source.WORD_BOX_RE.findall(sheet)
            ]
            for file, first, last, named in (
                ("main.tex", 6, 6, "Marigold"),
                ("main.tex", 9, 9, "Juniper"),
                ("main.tex", 11, 12, "Saffron"),
                ("main.tex", 11, 12, "Tamarind"),
                ("main.tex", 13, 13, "Wisteria"),
                ("main.tex", 19, 19, "Obsidian"),
                ("main.tex", 21, 21, "Dolomite"),
                ("part.tex", 1, 1, "Cardamom"),
            ):
                with self.subTest(word=named):
                    lines = read[src / file]
                    pieces = range_boxes(doc, src / file, lines, lines, pdf, sizes, (), None, read.get).pieces(
                        first, last
                    )
                    printed = {page for page, _, _, word in words if word == named}
                    self.assertTrue(printed)
                    self.assertEqual({page for page, _ in pieces}, printed)
                    held = {
                        (page, word)
                        for page, x, y, word in words
                        for at, (left, top, wide, high) in pieces
                        if at == page
                        and left <= x / sizes[page - 1][0] <= left + wide
                        and top <= y / sizes[page - 1][1] <= top + high
                    }
                    self.assertLessEqual({(page, named) for page in printed}, held)
                    own = set(re.findall(r"\w+", " ".join(lines[first - 1 : last])))
                    self.assertEqual({word for _, word in held if word.strip(".,") not in own}, set())
