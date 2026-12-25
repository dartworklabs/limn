"""limn.revisions.tex_error_parse: the errors of a TeX log, by which a comparison tells the manuscript's own from new ones.

Run: uv run pytest src/limn/revisions/tests/test_tex_error_parse.py
"""

import unittest

from limn.revisions.tex_error_parse import tex_errors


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
