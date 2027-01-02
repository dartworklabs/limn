"""limn.builds.cold_recipe.asked_engine: which TeX engine a manuscript asks for, by the text of its main file and
latexmkrc.

The engine line's own spellings are test_warm.py's EngineLine. Run: uv run pytest src/limn/builds/tests/test_engine_ask_parse.py
"""

import unittest

from limn.builds.cold_recipe import asked_engine
from limn.builds.engine_ask_parse import rc_pdf_mode


class RcPdfMode(unittest.TestCase):
    """A latexmkrc is Perl and none of it runs: only a plain statement of $pdf_mode counts."""

    def test_only_a_plain_statement_names_the_mode(self):
        """The last plain statement holds. A mode set in a block, by a condition or from an expression is Perl's to know,
        and one such line makes the whole file say nothing."""
        cases = (
            ("$pdf_mode = 5;\n", 5),
            ("$bibtex_use = 2; $pdf_mode=4; # LuaLaTeX\n", 4),
            ("$pdf_mode = 1;\n$pdf_mode = 5;\n", 5),
            ("# $pdf_mode = 5;\n$out_dir = 'build';\n", None),
            ("$pdf_mode = 0;\n", None),
            ("$pdf_mode = 55;\n", None),
            ("$pdf_mode = $ENV{MODE};\n", None),
            ("$pdf_mode = 5 if $ENV{XE};\n", None),
            ("if ($x) {\n  $pdf_mode = 5;\n}\n", None),
            ("$pdf_mode = 5;\nif ($x) { $pdf_mode = 4; }\n", None),
            ("", None),
        )
        for rc, mode in cases:
            with self.subTest(rc=rc):
                self.assertEqual(rc_pdf_mode(rc), mode)


class AskedEngine(unittest.TestCase):
    """The choice between what the two files say is the one the manuscript's own build makes."""

    def test_the_latexmkrc_holds_before_the_engine_line(self):
        """A program the latexmkrc has $pdflatex run is the engine of pdfLaTeX's mode; a way through DVI reads pdfLaTeX's
        sources; a manuscript that says nothing asks for nothing."""
        xe, lua = "% !TEX program = xelatex\n", "% !TEX program = lualatex\n"
        cases = (
            (xe, "", "xelatex"),
            (lua, "", "lualatex"),
            (lua, "$pdf_mode = 5;\n", "xelatex"),
            (xe, "$pdf_mode = 1;\n", "pdflatex"),
            ("", "$pdf_mode = 1;\n$pdflatex = 'xelatex %O %S';\n", "xelatex"),
            ("", "$pdflatex = 'lualatex %O %S';\n", "lualatex"),
            ("", "$pdf_mode = 3;\n", "pdflatex"),
            ("\\documentclass{article}\n", "", None),
        )
        for main, rc, engine in cases:
            with self.subTest(main=main, rc=rc):
                self.assertEqual(asked_engine(main, rc), engine)


if __name__ == "__main__":
    unittest.main()
