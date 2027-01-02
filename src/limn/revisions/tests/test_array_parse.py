"""Which environments of a document's own are an array inside a formula."""

import unittest

from limn.revisions.array_parse import array_setting, own_arrays


class OwnArrays(unittest.TestCase):
    """own_arrays() and the setting made of it."""

    def test_an_environment_around_an_array_is_one(self):
        """Whether it opens the array with \\begin or by its command, with arguments or without."""
        for definition in (
            rb"\newenvironment{smat}{\begin{smallmatrix}}{\end{smallmatrix}}",
            rb"\newenvironment{smat}[1][1]{\left(\begin{array}{cc}}{\end{array}\right)}",
            rb"\renewenvironment{smat}{\left[\smallmatrix}{\endsmallmatrix\right]}",
        ):
            with self.subTest(definition=definition):
                self.assertEqual(own_arrays([b"text", definition]), ("smat",))

    def test_an_environment_with_a_formula_of_its_own_is_none(self):
        """It stands in the text, where a box around it would change the page."""
        for definition in (
            rb"\newenvironment{system}{\[\begin{array}{l}}{\end{array}\]}",
            rb"\newenvironment{system}{\begin{equation}\begin{aligned}}{\end{aligned}\end{equation}}",
            rb"\newenvironment{note}{\begin{quote}}{\end{quote}}",
            b"\\newenvironment{note}{\\itshape}{}\n\nThe array: \\begin{array}{l}",
        ):
            with self.subTest(definition=definition):
                self.assertEqual(own_arrays([definition]), ())

    def test_the_setting_names_them_behind_the_known_ones(self):
        """One variable of latexdiff's configuration, its names parted by semicolons."""
        setting = array_setting([rb"\newenvironment{smat}{\begin{pmatrix}}{\end{pmatrix}}"])
        self.assertTrue(setting.startswith("ARRENV=tabularx;tabular;"), setting)
        self.assertTrue(setting.endswith(";smat"), setting)
        self.assertNotIn(",", setting)
