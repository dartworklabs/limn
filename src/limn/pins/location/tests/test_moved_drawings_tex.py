"""The lines of the words in a drawing that XeTeX moved as it wrote the PDF, on a real build.

pgf, and with it tcolorbox and mdframed, moves what a box holds by a command to the driver, so that SyncTeX records every
row of it where it stood before: a word then lies over the record of the row beside its own. The document here does the
same with the driver's own command and no package. Its words are few and stand all over it, so that only their order tells
the line.

Run: uv run pytest -q src/limn/pins/location/tests/test_moved_drawings_tex.py
"""

import random
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from limn.pins.location import source
from limn.platform.traced_pages import TracedPages

from helpers import needs_tex

WORDS = ["wall", "paper", "wallpaper", "water", "waterwall", "heat", "waterheat", "paperheat", "heatwall", "of", "a"]
BREAKS = "wall-paper water-wall water-heat paper-heat heat-wall"  # each part of a broken word is a word of its own too
ROW = 12  # points between two rows of the text, and by how much the drawing is moved


def moved_document(seed: int) -> list[str]:
    """A paragraph, a box of ten written lines whose text is moved one row down, and another paragraph."""
    rng = random.Random(seed)

    def lines(count: int) -> list[str]:
        """Lines of seven to twelve words."""
        return [" ".join(rng.choices(WORDS, k=rng.randrange(7, 13))) for _ in range(count)]

    return [
        "\\documentclass{article}",
        "\\begin{document}",
        f"\\hyphenation{{{BREAKS}}}",
        *lines(3),
        "",
        "\\setbox0=\\vbox{\\hsize=200pt",
        *lines(10),
        "}",
        "\\newdimen\\high \\high=\\ht0",
        f"\\setbox1=\\hbox{{\\special{{pdf:btrans matrix 1 0 0 1 0 -{ROW}}}\\box0\\special{{pdf:etrans}}}}",
        "\\wd1=0pt \\ht1=0pt \\dp1=0pt",
        f"\\noindent\\hbox to 200pt{{\\vrule width 0pt height \\high depth {ROW + 6}pt\\box1\\hss}}",
        "",
        *lines(3),
        "\\end{document}",
        "",
    ]


class MovedDrawingsTex(unittest.TestCase):
    """The words of moved_document, against the lines they are written on."""

    @needs_tex("xelatex", "pdftotext")
    def test_the_words_of_a_moved_drawing_are_told_their_own_lines(self) -> None:
        """What is printed follows the order of the source, so the n-th printed word is the n-th written one; a word that
        is broken over two rows is told its line by each part."""
        broken = 0
        for seed in (1, 6, 21):
            text = moved_document(seed)
            with self.subTest(seed=seed), tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / "main.tex").write_text("\n".join(text), encoding="utf-8")
                subprocess.run(
                    ["xelatex", "-no-shell-escape", "-synctex=1", "-interaction=nonstopmode", "main.tex"],
                    cwd=tmp,
                    check=True,
                    capture_output=True,
                    timeout=300,
                )
                pdf = Path(tmp) / "main.pdf"
                printed = source.level_words(source.PageWordsCache().read(pdf, 1, None), None)
                page = TracedPages().read(pdf, 1, lambda words=printed: words, lambda _name, lines=text: lines)
                assert page is not None
                parts = iter(
                    (word.text, {line for _, line in came.at} if came else set[int]())
                    for word, came in zip(printed, page.came, strict=True)
                )
                for number, line in enumerate(text, 1):
                    if not re.fullmatch("[a-z ]+", line):
                        continue
                    for word in line.split():
                        read, told = next(parts)
                        if read != word:
                            rest, last = next(parts)
                            self.assertEqual(read.rstrip("-") + rest, word)
                            self.assertEqual((number, last), (number, {number}))
                            broken += 1
                        self.assertEqual((number, word, told), (number, word, {number}))
        self.assertGreater(broken, 0, "the documents no longer break a word over two rows")


if __name__ == "__main__":
    unittest.main()
