"""What a line of a table says apart from its values (limn.pins.location.cells_rules), as LaTeX, Markdown and Typst write it."""

import unittest

from limn.pins.location.cells_rules import (
    cells_of,
    ends_row,
    frame_of,
    goes_on,
    is_number,
    is_worded,
    label_of,
)
from limn.pins.location.words_rules import LineText


class Texts(unittest.TestCase):
    """Cells and frames, as the three languages write them."""

    def test_cells(self):
        """A row is parted where its language parts it; a sentence and an escaped mark part nothing."""
        rows = {
            "  Seoul & 3.4 \\\\ \\hline": ["Seoul ", " 3.4 "],
            "| Seoul | 3.4 |": [" Seoul ", " 3.4 "],
            "  [Seoul], [3.4],": ["Seoul", "3.4"],
            "Seoul \\& Busan had 3.4 kW.": [],
            "The load was 3.4 kW.": [],
        }
        for line, cells in rows.items():
            with self.subTest(line=line):
                self.assertEqual(list(cells_of(LineText(line))), cells)

    def test_a_number_in_a_name_is_no_value(self):
        """What a new computation leaves alone stays in the frame: numbers of a name, a date, a label, a version."""
        for name in ("ResNet-50", "fig1", "2024-05-01", "tab:3", "v1.2", "3rd"):
            with self.subTest(name=name):
                self.assertEqual(frame_of(LineText(name)).values, ())
        self.assertEqual(frame_of(LineText("$-3.4 \\pm 0.2$ and 1,200")).values, ("-3.4", "0.2", "1,200"))

    def test_a_row_with_something_before_its_first_cell(self):
        """A rule above the row and the command of a cell over several rows are no part of its name; a cell over several
        columns is followed by empty ones."""
        rows = {
            "\\midrule Seoul & 3.4 \\\\": ["Seoul ", " 3.4 "],
            "\\cmidrule(lr){1-2} Seoul & 3.4 \\\\": ["Seoul ", " 3.4 "],
            "\\multirow{2}{*}{Seoul} & day \\\\": ["Seoul", "day"],
            "\\multicolumn{2}{c}{Winter} & 3.4 \\\\": ["Winter", "", "3.4"],
            "  [Seoul], table.cell(fill: red)[3.4],": ["Seoul", "3.4"],
            "\\multirow{2}{*}{Seoul} north & {day} \\\\": ["{Seoul} north", "{day}"],
        }
        for line, cells in rows.items():
            with self.subTest(line=line):
                self.assertEqual([cell.strip() for cell in cells_of(LineText(line))], [cell.strip() for cell in cells])

    def test_rows_that_look_like_part_of_an_equation(self):
        """A sign before a number, an arrow in the first cell and a third column are of a table; the end of the row says
        that every mark parts two cells."""
        for line, count in {
            " & 3.4 \\\\": 2,
            "Loss & + x \\\\": 2,
            " & + x & 3 \\\\": 3,
            "\\to & 3.4 \\\\": 2,
            "R&D & 3.4 \\\\": 3,
        }.items():
            with self.subTest(line=line):
                self.assertEqual(len(cells_of(LineText(line))), count)

    def test_lines_with_the_marks_of_a_row_that_are_none(self):
        """The rule under the head of a Markdown table, an equation set on its relation or its next term, two rows in one
        line, and the mark in a name."""
        for line in (
            "|:---|---:|",
            "f(x) &= a + b \\\\",
            "  & + c \\\\",
            "f(x) &= a & b",
            "A & 1 \\\\ B & 2 \\\\",
            "The R&D of AT&T",
        ):
            with self.subTest(line=line):
                self.assertEqual(cells_of(LineText(line)), ())

    def test_a_cell_broken_into_lines_is_one_cell(self):
        """The mark that ends a row ends none within a group."""
        for name in ("\\makecell{Seoul \\\\ north}", "\\makecell{\\textbf{Seoul} \\\\ north}"):
            for end in (" \\\\", ""):  # the last row of a table needs no end
                with self.subTest(name=name, end=end):
                    self.assertEqual(len(cells_of(LineText(name + " & 3.4" + end))), 2)

    def test_what_is_written_as_a_name(self):
        """A word, a letter as a command, an ordinal with its word; not a measurement, a number or a mark."""
        for cell in (
            "Seoul",
            "$\\alpha$",
            "2nd floor",
            "3D-ResNet",
            "Case 3",
            "\\textsc{Case 3}",
            "$\\alpha_1$",
            "ResNet-50",
            "서울",
        ):
            with self.subTest(cell=cell):
                self.assertTrue(is_worded(frame_of(LineText(cell))))
        for cell in ("5 kW", "25M", "10fps", "3.4", "--", "", "$1.2 \\pm 0.1$", "\\num{1e-4}"):
            with self.subTest(cell=cell):
                self.assertFalse(is_worded(frame_of(LineText(cell))))

    def test_the_colour_of_a_cell_is_no_value(self):
        """The share of a colour is a number, and none of the row's."""
        self.assertEqual(frame_of(LineText("\\cellcolor{red!20} 3.4")), frame_of(LineText("3.4")))
        self.assertEqual(frame_of(LineText("\\rowcolor[gray]{0.9} Seoul")), frame_of(LineText("Seoul")))

    def test_what_marks_the_best_value_is_no_part_of_its_cell(self):
        """Up to three of them, one in another: a group, a command and a colour in it."""
        for held in ("{3.4}", "{\\bf 3.4}", "\\textbf{3.4}", "{\\textbf{\\underline{3.4}}}"):
            with self.subTest(held=held):
                self.assertEqual(frame_of(LineText(held)), frame_of(LineText("3.4")))

    def test_a_whole_number_alone_in_its_cell(self):
        """It may count the rows; one of thousands of digits, which Python reads as no number, counts none."""
        for held, answer in {"7": True, "3.4": False, "7 8": False, "7 kW": False, "7" * 5000: False}.items():
            with self.subTest(held=held[:9]):
                self.assertIs(is_number(frame_of(LineText(held))), answer)

    def test_the_stars_around_a_value_of_a_markdown_table_are_its_look(self):
        """Bold and italic numbers are the numbers; the star of a significance level, on one side, belongs to the text."""
        for held in ("*3.4*", "**3.4**", "***3.4***", "Seoul ** 3.4**"):
            with self.subTest(held=held):
                self.assertEqual(frame_of(LineText(held)), frame_of(LineText(held.replace("*", ""))))
        self.assertNotEqual(frame_of(LineText("3.4*")), frame_of(LineText("3.4")))

    def test_an_index_and_an_argument_are_no_values(self):
        """x_{1} and f(1) are names, and x_{2} and f(2) others."""
        for name in ("x_{1}", "f(1)", "x^{2}"):
            with self.subTest(name=name):
                self.assertEqual(frame_of(LineText(name)).values, ())

    def test_the_number_that_names_a_line(self):
        """The number behind the first word of a line of its own, which ends there."""
        for line, number in {
            "\\item Case 1: the load": "1",
            "\\caption{Table 3. Loads}": "3",
            "Step 2, then": "2",
            "The load was 4.5 kW.": "",
            "The load is 4 kW.": "",
        }.items():
            with self.subTest(line=line):
                self.assertEqual(label_of(LineText(line)), number)

    def test_a_row_on_several_lines(self):
        """It goes on where a cell stands in a line without the end of the row, and ends with it; a comment ends none."""
        below = LineText("  & 2.5 \\\\")
        for line, starts in {
            "Seoul & 1.5": True,
            "Seoul": True,
            "Seoul & 1.5 \\\\": False,
            "Seoul \\\\": False,
            "The R&D of AT&T": False,
            "| Seoul | R & D |": False,
            "\\midrule": False,
            "% the sites": False,
        }.items():
            with self.subTest(line=line):
                self.assertEqual(goes_on(LineText(line), below), starts)
        self.assertFalse(goes_on(LineText("Seoul"), LineText("Busan")))
        self.assertTrue(ends_row(LineText("  & 2.5 \\tabularnewline")))
        self.assertFalse(ends_row(LineText("  & 2.5 % was 3.5 \\\\")))


if __name__ == "__main__":
    unittest.main()
