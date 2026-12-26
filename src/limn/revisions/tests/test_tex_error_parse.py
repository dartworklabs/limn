"""limn.revisions.tex_error_parse: the errors of a TeX log, by which a comparison tells the manuscript's own from new ones
and the engine a manuscript needs.

Run: uv run pytest src/limn/revisions/tests/test_tex_error_parse.py
"""

import unittest

from limn.revisions.tex_error_parse import missing_fonts, stopped_early, tex_errors, wanted_engine


class TexErrors(unittest.TestCase):
    """The names two logs are compared by."""

    def test_each_error_is_named_once_and_an_undefined_command_by_itself(self):
        """The text around an error differs between two builds and is left out; TeX's closing line is no error."""
        log = (
            "! Undefined control sequence.\nl.12 some words \\foo\n                     more\n"
            "! Undefined control sequence.\n<argument> \\bar \n                 x\nl.13 \\section{\\bar x}\n\n"
            "! LaTeX Error: File `a.png' not found.\n\nl.14 }\n"
            "! LaTeX Error: File `a.png' not found.\n\nl.15 }\n"
            "!  ==> Fatal error occurred, no output PDF file produced!\n"
        )
        self.assertEqual(
            tex_errors(log),
            ["Undefined control sequence \\foo", "Undefined control sequence", "LaTeX Error: File `a.png' not found."],
        )
        self.assertEqual(tex_errors("no ! error here\n"), [])

    def test_a_packages_error_is_named_by_the_line_its_message_goes_on_in(self):
        """LaTeX3 packages end the first line at "Error:"; two different ones of a package must not pass for the same."""
        log = '! Package fontspec Error: \n(fontspec)                The font "A" cannot be found; this may\n(fontspec)  be\n'
        self.assertEqual(tex_errors(log), ['Package fontspec Error: The font "A" cannot be found; this may'])


class WantedEngine(unittest.TestCase):
    """What the first error of a pdfLaTeX run says of the engine."""

    def test_the_packages_own_words_name_the_engine(self):
        """The messages packages stop with, as pdfLaTeX's log has them. XeLaTeX is named when either engine would do."""
        cases = (
            (
                "! Fatal Package fontspec Error: The fontspec package requires either XeTeX or\n"
                "(fontspec)                      LuaTeX.\n",
                "xelatex",
            ),
            ("! Critical Package xeCJK Error: The xeCJK package requires XeTeX to function.\n", "xelatex"),
            ('! Undefined control sequence.\nl.7 \\XeTeXlinebreaklocale\n                 "ko"\n', "xelatex"),
            ("* XeTeX is required to compile this document.\n****\n\n! Emergency stop.\n", "xelatex"),
            (
                "(/tex/xelatex/a.sty)\n* LuaTeX is required to compile this document.\n****\n\n! Emergency stop.\n",
                "lualatex",
            ),
            ("! Package luatexja-core Error: This package requires Lua(HB)(La)TeX.\n", "lualatex"),
            ("! Undefined control sequence.\nl.7 \\directlua\n              {x}\n", "lualatex"),
        )
        for log, engine in cases:
            with self.subTest(log=log):
                self.assertEqual(wanted_engine(log), engine)

    def test_an_error_about_anything_else_names_none(self):
        """Another engine would hide such an error or set wrong letters: a missing file whose folder has an engine's name,
        letters in another encoding, a stop without a reason, or a later error than the first."""
        for log in (
            "(/usr/share/tex/xelatex/a.sty)\n! LaTeX Error: File `a.png' not found.\n",
            '! LaTeX Error: Invalid UTF-8 byte "C1.\n',
            "(/usr/share/tex/xelatex/a.sty)\n! Emergency stop.\n",
            "! Missing $ inserted.\n! Critical Package xeCJK Error: The xeCJK package requires XeTeX to function.\n",
            "XeTeX is mentioned, nothing failed\n",
        ):
            with self.subTest(log=log):
                self.assertIsNone(wanted_engine(log))


class XeTeXLogs(unittest.TestCase):
    """What a XeTeX log says that pdfTeX has no counterpart for."""

    def test_a_missing_font_is_named_whole(self):
        """Each font once, also where the message goes on in a second line or TeX breaks a long line within the name."""
        long = 'The font "Acme Myeongjo" cannot be found; this may be'
        broken = "! Package fontspec Error: ".ljust(66, "x") + long
        log = (
            '! Package fontspec Error: \n(fontspec)                The font "Acme Batang" cannot be found;\n'
            + broken[:79] + "\n" + broken[79:] + "\n"
            + '! Package fontspec Error: The font "Acme Batang" cannot be found; this may be\n'
        )  # fmt: skip
        self.assertEqual(missing_fonts(log), ("Acme Batang", "Acme Myeongjo"))
        self.assertEqual(missing_fonts("LaTeX Font Warning: Font shape `TU/x/m/n' undefined\n"), ())

    def test_a_run_that_gave_up_is_told_from_one_with_errors(self):
        """XeTeX leaves the pages before such an end as a PDF, which must not pass for the whole document."""
        self.assertTrue(stopped_early("! Undefined control sequence.\n! Emergency stop.\n<*> a.tex\n"))
        self.assertTrue(stopped_early("! Undefined control sequence.\n(That makes 100 errors; please try again.)\n"))
        self.assertFalse(stopped_early("! Undefined control sequence.\nOutput written on a.xdv (3 pages).\n"))
