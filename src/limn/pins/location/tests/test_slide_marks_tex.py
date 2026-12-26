"""A line inside a beamer frame, on a real build: its mark on every overlay that prints it, over its words alone, and a drag
on a frame with code.

beamer reads a frame whole and TeX tags all of it with the line of \\end{frame}, so `synctex view` answers a line inside
with the head or the foot of another page. Where each word prints is read independently of the code under test, from
pdftotext: every word of the deck stands in it once.

Run: uv run pytest -q src/limn/pins/location/tests/test_slide_marks_tex.py
"""

import re
import shutil
import subprocess
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path

from limn.builds import built_source
from limn.builds.published_maps import BuildMapCache
from limn.builds.queries import BuildQueries
from limn.pins.location import source
from limn.pins.location.input import PickRequest
from limn.pins.location.resolve import PickContext, Picked, pick, range_boxes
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


CODE = r"""\documentclass{beamer}
\begin{document}
\begin{frame}[fragile]{Harbour}
  Marigold opens the frame.
\begin{verbatim}
Juniper = Saffron
\end{verbatim}
\end{frame}
\begin{frame}[fragile]{Lanterns}
\begin{verbatim}
Wisteria
\end{verbatim}
\end{frame}
\end{document}
"""


@dataclass(frozen=True)
class Deck:
    """A built deck: its document, its PDF, the size of each page, and every word as (page, x, y, word) at its middle."""

    doc: Doc
    pdf: Path
    sizes: tuple[tuple[float, float], ...]
    words: list[tuple[int, float, float, str]]


def built(test: unittest.TestCase, files: dict[str, str]) -> Deck:
    """The deck of files, main.tex among them, built in the document's build copy as the server does."""
    needs_tex_files(test, "beamer.cls")
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    root = Path(folder.name).resolve()
    src, state = root / "ms", root / "state"
    src.mkdir()
    doc = Doc("d", "D", "tex", src, src / "main.tex", paths=RunPaths(src, src / "main.tex", state), root=False)
    doc.build.mkdir(parents=True)
    for name, text in files.items():
        (src / name).write_text(text, encoding="utf-8")
        (doc.build / name).write_text(text, encoding="utf-8")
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
    sizes = tuple(tuple(map(float, re.findall(r'(?:width|height)="([\d.]+)"', sheet)[:2])) for sheet in sheets)
    words = [
        (page, (float(x0) + float(x1)) / 2, (float(y0) + float(y1)) / 2, word)
        for page, sheet in enumerate(sheets, 1)
        for x0, y0, x1, y1, word in source.WORD_BOX_RE.findall(sheet)
    ]
    return Deck(doc, pdf, sizes, words)


class SlidesTex(unittest.TestCase):
    """Marks and drags on the slides of DECK and CODE."""

    @needs_tex("pdflatex", "synctex", "pdftotext")
    def test_a_line_of_a_frame_is_marked_on_every_overlay_that_prints_it(self):
        """The bullet of the second overlay from there on, the line under all of them, a line that prints on ten overlays,
        and a frame shown again: a mark on each page that prints the line's word, around it and no word of another
        line."""
        deck = built(self, {"main.tex": DECK, "part.tex": PART})
        doc, pdf, sizes, words = deck.doc, deck.pdf, deck.sizes, deck.words
        src = doc.src
        read = {src / "main.tex": DECK.splitlines(), src / "part.tex": PART.splitlines()}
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
                pieces = range_boxes(doc, src / file, lines, lines, pdf, sizes, (), None, read.get).pieces(first, last)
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

    @needs_tex("pdflatex", "synctex", "pdftotext")
    def test_a_file_that_beamer_left_beside_the_manuscript_is_no_answer(self):
        """beamer writes a fragile frame in main.vrb and reads that. An author who builds in the manuscript's own folder has
        the last frame's there, and a drag is answered with the lines of main.tex all the same."""
        deck = built(self, {"main.tex": CODE})
        doc = deck.doc
        shutil.copy(doc.build / "main.vrb", doc.src / "main.vrb")
        pages = doc.dir / "pages"
        pages.mkdir()
        shutil.copy(deck.pdf, pages / doc.pdf_name)
        shutil.copy(deck.pdf.with_suffix(".synctex.gz"), (pages / doc.pdf_name).with_suffix(".synctex.gz"))
        record = built_source.collect(doc.src, ["main.tex"], ["main.tex", "main.vrb"])
        (pages / built_source.SOURCE_NAME).write_text(built_source.encode(record), encoding="utf-8")
        ctx = PickContext(doc.src, (), doc.paths.state, source.TokenCache(), lambda *_: [], BuildQueries(BuildMapCache))
        for named, line in (("Marigold", 4), ("Juniper", 6), ("=", 6), ("Wisteria", 11)):
            with self.subTest(word=named):
                page, x, y = next((page, x, y) for page, x, y, word in deck.words if word == named)
                box = (x - 3, y - 3, x + 3, y + 3)
                said = pick(doc, PickRequest(pages, page, box, deck.sizes[page - 1], None, deck.sizes), ctx)
                assert isinstance(said, Picked)
                self.assertEqual(said.file.name, "main.tex")
                self.assertTrue(said.traced.lo <= line <= said.traced.hi, (said.traced.lo, said.traced.hi))
