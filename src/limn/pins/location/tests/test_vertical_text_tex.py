"""Where the words of Japanese text came from that is set from the top of the page down, its lines from right to left.

SyncTeX records such a text as rows across the page. The lines a test expects were read off the document by hand.

Run: uv run pytest -q src/limn/pins/location/tests/test_vertical_text_tex.py
"""

import shutil
import subprocess
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

from limn.pins.location import source
from limn.platform.traced_pages import TracedPages

from helpers import kpsewhich, needs_tex

TEXT = """\\documentclass[uplatex,dvipdfmx]{utarticle}
\\begin{document}
壁の温度は夏に高く、冬に低い。

窓から入る熱を測った結果である。

建物の模型で実験した。
\\end{document}
"""


class VerticalTextTex(unittest.TestCase):
    """Three short paragraphs, each one column."""

    @needs_tex("pdftotext")
    def test_each_column_is_of_its_paragraph(self) -> None:
        """Every word is told the one line that wrote it, and its stops are those of the source."""
        if not (shutil.which("uplatex") and shutil.which("dvipdfmx") and kpsewhich("utarticle.cls")):
            self.skipTest("no upLaTeX with utarticle.cls is installed")  # nor in CI (docs/handbook/verification.md)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            (home / "main.tex").write_text(TEXT, encoding="utf-8")
            for command in (
                ["uplatex", "-synctex=1", "-interaction=nonstopmode", "main.tex"],
                ["dvipdfmx", "main.dvi"],
            ):
                subprocess.run(command, cwd=home, check=True, capture_output=True, timeout=120)
            pdf, lines = home / "main.pdf", TEXT.split("\n")

            def read(name: str) -> Sequence[str] | None:
                """The lines of main.tex, None for a file that is not the manuscript's."""
                return lines if Path(name).name == "main.tex" else None

            words = source.PageWordsCache().read(pdf, 1, None)
            page = TracedPages().read(pdf, 1, lambda: words, read)
        self.assertIsNotNone(page)
        assert page is not None
        told: dict[int, str] = {}
        for word, came in zip(words, page.came, strict=True):
            if word.text != "1":  # the page's number
                self.assertEqual(len(came.at) if came else 0, 1, word)
                assert came is not None
                told[came.at[0][1]] = told.get(came.at[0][1], "") + word.text
        self.assertEqual(told, {number: lines[number - 1] for number in (3, 5, 7)})


if __name__ == "__main__":
    unittest.main()
