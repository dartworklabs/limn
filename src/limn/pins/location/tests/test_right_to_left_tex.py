"""Where the words of a page came from whose text is read from right to left, and how a drag quotes them.

XeTeX records such a row from the left, the last word first, and LuaTeX from the right; pdftotext answers the letters as
they lie on the page. The lines a test expects were read off the document by hand.

Run: uv run pytest -q src/limn/pins/location/tests/test_right_to_left_tex.py
"""

import re
import subprocess
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

from limn.pins.location import source
from limn.platform.traced_pages import TracedPages

from helpers import needs_tex

LINES = (
    "קיץ חלון שיטה מדידה תוצאות בניין אנרגיה טמפרטורה",
    "ניתוח קיר עיר מחקר LaTeX package גדול חורף",
    "אוויר בידוד זרימה מקדם לחץ חיצוני פנימי משטח",
    "נתונים השוואה קטן מודל חום קרינה רוח מעבדה",
)
SLANTED = re.compile("(?i)italic|oblique|bold")
XETEX = "\\TeXXeTstate=1\n\\everypar{\\setbox0\\lastbox\\beginR\\box0\\relax}\n"
LUATEX = "\\textdir TRT\\pardir TRT\\bodydir TRT\\pagedir TRT\n"


def hebrew_font() -> str:
    """The file of a font of this machine with Hebrew letters, "" where it has none."""
    try:
        found = subprocess.run(["fc-list", ":lang=he", "file"], capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return ""
    files = sorted(line.split(":")[0] for line in found.stdout.splitlines())
    upright = [file for file in files if file.endswith((".ttf", ".otf")) and not SLANTED.search(file)]
    return next(iter(upright), "")


class RightToLeftTex(unittest.TestCase):
    """A paragraph written on four lines, and what is said of its words."""

    def words_of(self, engine: str, direction: str) -> tuple[list[tuple[str, tuple[int, ...]]], str]:
        """Build the paragraph and answer the words of its page in the order they are given, each with the lines it is
        said to come from, and the text a drag over all of them quotes."""
        font = hebrew_font()
        if not font:
            self.skipTest("no font with Hebrew letters is installed")
        body = "\n".join(LINES).replace(
            "LaTeX package",
            "\\hbox{\\textdir TLT LaTeX package}" if "dir" in direction else "\\beginL LaTeX package\\endL{}",
        )
        text = (
            f'\\documentclass{{article}}\n\\pagestyle{{empty}}\\font\\hebrew="[{font}]" at 10pt\n\\begin{{document}}\n'
            f"{direction}\\hebrew\n{body}\n\n\\end{{document}}\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            (home / "main.tex").write_text(text, encoding="utf-8")
            subprocess.run(
                [engine, "-no-shell-escape", "-synctex=1", "-interaction=nonstopmode", "-halt-on-error", "main.tex"],
                cwd=home,
                check=True,
                capture_output=True,
                timeout=120,
            )
            lines, pdf = text.split("\n"), home / "main.pdf"

            def read(name: str) -> Sequence[str] | None:
                """The lines of main.tex, None for a file that is not the manuscript's."""
                return lines if Path(name).name == "main.tex" else None

            words = source.PageWordsCache().read(pdf, 1, None)
            page = TracedPages().read(pdf, 1, lambda: words, read)
            if page is None:
                raise LookupError("the build kept no record of its page")
            quoted = source.region_text(pdf, 1, 0, 0, 612, 792, source.PageWordsCache())
        first = lines.index(body.split("\n")[0]) + 1
        said = [
            (word.text, () if came is None else tuple(line - first for _, line in came.at))
            for word, came in zip(words, page.came, strict=True)
        ]
        return said, quoted

    def assert_told(self, engine: str, direction: str) -> None:
        """Hold every word of the paragraph to the line that wrote it, the words to the order they are read in, and the
        quote to the letters a keyboard gives."""
        said, quoted = self.words_of(engine, direction)
        self.assertEqual(said, [(word, (at,)) for at, line in enumerate(LINES) for word in line.split()])
        self.assertEqual(quoted.split(), " ".join(LINES).split())

    @needs_tex("xelatex", "pdftotext")
    def test_a_paragraph_xetex_set_is_told_line_by_line(self) -> None:
        """XeTeX turns each row round before it records it."""
        self.assert_told("xelatex", XETEX)

    @needs_tex("lualatex", "pdftotext")
    def test_a_paragraph_luatex_set_is_told_line_by_line(self) -> None:
        """LuaTeX records a row from the right, and its boxes at their right edges."""
        self.assert_told("lualatex", LUATEX)


if __name__ == "__main__":
    unittest.main()
