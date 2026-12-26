"""Where a drag comes from and where a line prints, asked of a piece of a real build and of the whole of it.

Builds of the three engines, long enough to be split, with what moves lines away from their pages: \\input and \\include,
two columns, floats that wait for a later page, footnotes, a table of contents, blank lines and a file read twice. Every
line and a grid of points on every page are asked both ways.

Run: uv run pytest -q src/limn/pins/location/tests/test_pieces_tex.py
"""

import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from limn.pins.location import source
from limn.platform import synctex_pieces

from helpers import needs_tex


def text_of(first: int, count: int) -> str:
    """`count` blocks numbered from `first`: paragraphs of several source lines or of one, headings with blank lines
    about them, lists, formulas, footnotes and floats, some of which only a page of floats can take."""
    words = "words of a source line that is long enough to break a printed line somewhere"
    kinds = (
        f"Opening %d with {words}\nand {words}\nand its end.",
        f"One line %d {' and '.join([words] * 7)}.",
        f"\\section{{Part %d}}\n\n\n% a comment\n\nText under it, {words}.",
        f"\\begin{{itemize}}\n\\item First %d, {words}\n\\item Second, {words}\n{words}\n\\end{{itemize}}",
        "\\begin{equation}\n  a_{%d} = b\n  + c\n\\end{equation}",
        f"A note\\footnote{{Number %d, {words}\nand {words}.}} in the text.",
        "\\begin{figure}[tp]\n\\centering\n\\rule{3cm}{5cm}\n\\caption{Figure %d}\n\\end{figure}",
        "\\begin{table}[p]\n\\centering\n\\begin{tabular}{lr}\na & %d \\\\\nb & 2 \\\\\n\\end{tabular}\n\\caption{T}\n\\end{table}",
    )
    return "\n\n".join(kinds[n % len(kinds)].replace("%d", str(n)) for n in range(first, first + count)) + "\n"


class PiecesTex(unittest.TestCase):
    """Every answer of source.synctex_view and source.synctex_edit with the pieces of a build, against those without."""

    def pieces_answer_as_the_whole(self, engine: str, options: str) -> None:
        """Build the document with `engine` and the class `options`, split it into short pieces, and hold every line of
        its files and a grid of points on each page to the same answers from the pieces as from the whole file. Most of
        them have to be asked of a piece, or the test says nothing."""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            files = {
                "main.tex": "",
                "sec/a.tex": text_of(100, 24),
                "ch.tex": text_of(200, 24),
                "twice.tex": text_of(300, 3),
            }
            files["main.tex"] = (
                "\\documentclass[%s]{article}\n\\setlength{\\textheight}{20\\baselineskip}\n\\begin{document}\n"
                % options
                + "\\tableofcontents\n%s\n\\input{sec/a}\n\\input{twice}\n%s\n" % (text_of(1, 24), text_of(50, 16))
                + "\\include{ch}\n\\input{twice}\n%s\n\\end{document}\n" % text_of(80, 8)
            )
            (home / "sec").mkdir()
            for name, text in files.items():
                (home / name).write_text(text, encoding="utf-8")
            for _ in range(2):  # the second run prints the table of contents
                subprocess.run(
                    [engine, "-no-shell-escape", "-synctex=1", "-interaction=nonstopmode", "main.tex"],
                    cwd=home,
                    check=True,
                    capture_output=True,
                    timeout=300,
                )
            whole = home / "whole"
            whole.mkdir()
            shutil.copy(home / "main.synctex.gz", whole)
            with (
                mock.patch.object(synctex_pieces, "_long_enough", return_value=True),
                mock.patch.object(synctex_pieces, "PIECE_PAGES", 6),
                mock.patch.object(synctex_pieces, "PIECE_SHARED", 2),
            ):
                self.assertTrue(synctex_pieces.write_pieces(home / "main.synctex.gz", home))
            split, whole = home / "main.pdf", whole / "main.pdf"
            lines = [(str(home / name), n) for name in files for n in range(1, len(files[name].splitlines()) + 9)]
            pages = range(1, 1 + max(int(p.stem.split("-")[1].split(".")[0]) for p in home.glob("synctex-pages/*.gz")))
            points = [(page, x, y) for page in pages for x in (0, 150, 290, 420) for y in (0, 130, 210, 300, 640)]
            for ask, asked in ((source.synctex_view, lines), (source.synctex_edit, points)):
                with ThreadPoolExecutor(4) as pool:
                    of_piece = list(pool.map(ask, [split] * len(asked), *zip(*asked, strict=True)))
                    of_whole = list(pool.map(ask, [whole] * len(asked), *zip(*asked, strict=True)))
                self.assertTrue(any(of_whole), "the document no longer prints")
                answers = zip(asked, of_piece, of_whole, strict=True)
                self.assertEqual([told for told in answers if told[1] != told[2]], [], (engine, options))
            by_piece = [synctex_pieces.piece_of_line(split, name, line) != split for name, line in lines]
            self.assertGreater(sum(by_piece), 0.6 * len(lines))
            self.assertTrue(all(synctex_pieces.piece_of_page(split, page) != split for page in pages))

    @needs_tex("pdflatex", "synctex")
    def test_pdftex_pieces_answer_as_the_whole(self) -> None:
        """pdfTeX, one column."""
        self.pieces_answer_as_the_whole("pdflatex", "10pt")

    @needs_tex("lualatex", "synctex")
    def test_luatex_pieces_answer_as_the_whole(self) -> None:
        """LuaTeX, whose lines hold a record of the line being read as the page left; two columns."""
        self.pieces_answer_as_the_whole("lualatex", "twocolumn")

    @needs_tex("xelatex", "synctex")
    def test_xetex_pieces_answer_as_the_whole(self) -> None:
        """XeTeX, two columns."""
        self.pieces_answer_as_the_whole("xelatex", "twocolumn")


if __name__ == "__main__":
    unittest.main()
