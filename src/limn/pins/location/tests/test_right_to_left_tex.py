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


def built(home: Path, engine: str, text: str) -> Path:
    """The PDF that engine builds of text as main.tex in the folder home, with its record beside it."""
    (home / "main.tex").write_text(text, encoding="utf-8")
    subprocess.run(
        [engine, "-no-shell-escape", "-synctex=1", "-interaction=nonstopmode", "-halt-on-error", "main.tex"],
        cwd=home,
        check=True,
        capture_output=True,
        timeout=120,
    )
    return home / "main.pdf"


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
            lines, pdf = text.split("\n"), built(Path(tmp).resolve(), engine, text)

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

    def assert_names_told(self, engine: str, direction: str, name: str, words: str) -> None:
        """Build a paragraph of English whose short last row is mostly a Hebrew name, and one row of Hebrew that is mostly a Latin
        name, and hold the words of these rows to their lines. `name` and `words` set their {} in the other
        direction."""
        font = hebrew_font()
        if not font:
            self.skipTest("no font with Hebrew letters is installed")
        lines = [
            f'\\documentclass{{article}}\\pagestyle{{empty}}\\parindent0pt\\font\\hebrew="[{font}]" at 10pt',
            "\\TeXXeTstate=1" if engine == "xelatex" else "",
            "\\begin{document}",
            "Alpha bravo charlie delta echo foxtrot golf hotel india juliet\\hfil\\break",
            "Next " + name.replace("{}", "ירושלים וחיפה"),
            "end.",
            "",
            "{" + direction.replace("\n", "") + "\\hebrew",
            "חלון " + words.replace("{}", "Jerusalem"),
            "סוף.\\par}",
            "\\end{document}",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            pdf = built(Path(tmp).resolve(), engine, "\n".join(lines))
            words_there = source.PageWordsCache().read(pdf, 1, None)
            page = TracedPages().read(pdf, 1, lambda: words_there, lambda name: lines)
        if page is None:
            raise LookupError("the build kept no record of its page")
        said = {
            word.text: [line for _, line in came.at]
            for word, came in zip(words_there, page.came, strict=True)
            if came is not None
        }
        want = {"Next": 5, "ירושלים": 5, "וחיפה": 5, "end.": 6, "חלון": 9, "Jerusalem": 9, "סוף.": 10}
        self.assertEqual({word: said.get(word) for word in want}, {word: [line] for word, line in want.items()})

    @needs_tex("xelatex", "pdftotext")
    def test_a_row_xetex_set_that_is_mostly_a_foreign_name_is_told_line_by_line(self) -> None:
        """The letters of the row lean the other way than its text."""
        self.assert_names_told(
            "xelatex", XETEX, "{\\hebrew\\beginR {}\\endR}", "{\\fontencoding{OT1}\\selectfont\\beginL {}\\endL}"
        )

    @needs_tex("lualatex", "pdftotext")
    def test_a_row_luatex_set_that_is_mostly_a_foreign_name_is_told_line_by_line(self) -> None:
        """The letters of the row lean the other way than its text."""
        self.assert_names_told(
            "lualatex", "\\textdir TRT\\pardir TRT", "{\\textdir TRT\\hebrew {}}", "{\\textdir TLT\\rmfamily {}}"
        )

    def marks_hold_their_words(self, engine: str, direction: str) -> None:
        """Build one paragraph in each of two columns, the second of another word. The mark of a paragraph's lines is
        one piece that ends within 4 points of the paragraph's words on the right, and within a word (15 points) of
        them on the left, where a row may fall short of its column."""
        font = hebrew_font()
        if not font:
            self.skipTest("no font with Hebrew letters is installed")
        others = ["חלון " * 9] * 4
        text = (
            f'\\documentclass[twocolumn]{{article}}\n\\pagestyle{{empty}}\\font\\hebrew="[{font}]" at 10pt\n'
            f"\\begin{{document}}\n{direction}\\hebrew\n{'קיר ' * 40}\n\n\\newpage\n"
            + "\n".join(others)
            + "\n\n\\end{document}\n"
        )
        lines = text.split("\n")
        with tempfile.TemporaryDirectory() as tmp:
            pdf = built(Path(tmp).resolve(), engine, text)
            words = source.PageWordsCache().read(pdf, 1, None)
            for word, (first, last) in {
                "קיר": (lines.index("קיר " * 40) + 1,) * 2,
                "חלון": (lines.index(others[0]) + 1, lines.index(others[0]) + 4),
            }.items():
                with self.subTest(word=word):
                    own = [w for w in words if w.text == word]
                    self.assertGreater(len(own), 30)
                    mark = source.boxes_for_range(pdf, "main.tex", None, lines, first, last, [(612, 792)], 8)
                    self.assertEqual(len(mark), 1)
                    left, right = mark[0][1][0] * 612, (mark[0][1][0] + mark[0][1][2]) * 612
                    self.assertTrue(-15 < left - min(w.left for w in own) < 4, left)
                    self.assertLessEqual(abs(right - max(w.right for w in own)), 4)

    @needs_tex("xelatex", "pdftotext", "synctex")
    def test_a_mark_stands_on_the_words_xetex_set(self) -> None:
        """XeTeX records a row at its left edge."""
        self.marks_hold_their_words("xelatex", XETEX)

    @needs_tex("lualatex", "pdftotext", "synctex")
    def test_a_mark_stands_on_the_words_luatex_set(self) -> None:
        """LuaTeX records a row at its right edge: the mark ran as far to the right of the words as they are wide, over
        the margin or the other column."""
        self.marks_hold_their_words("lualatex", LUATEX)


if __name__ == "__main__":
    unittest.main()
