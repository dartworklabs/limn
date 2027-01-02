"""A drag on words that a macro prints, and a drag on a table in a manuscript split with \\input.

Two ways a pin landed where nobody dragged (docs/handbook/domain.md §역변환이 두 경로인 이유). The words a macro prints stand in its
definition, not on the line that calls it, so the definition took the drag: a preamble line for a name in a sentence, a
macro file for an equation. And TeX sets a tabularx's X columns when the page is put out, so SyncTeX names the line and
file it is reading by then: the main file's \\end{document} for a table of another file.

MacroWords, HeldShare and MiddleLines pin the pure rules; MacroFile, HitsBeside and PlacedElsewhere the choice of a file,
with SyncTeX stubbed; RealSplitManuscript and RealMacros run a real build.

Run: uv run pytest -q src/limn/pins/location/tests/test_macros_and_inputs.py
"""

import dataclasses
import os
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from unittest import mock

from hypothesis import given, strategies as st

from limn.builds import built_source, document_store
from limn.builds.values import BuildOk
from limn.pins.location import (
    http as location_http,
    input as location_input,
    range_choice,
    resolve as pick_resolve,
    source as pick_source,
    tex_macros,
    tex_words,
)
from limn.pins.location.rotation_values import PageFrame, TurnedPage
from limn.runtime.documents import Doc

from helpers import Base, needs_tex, needs_tex_files, pick, ps

ENVS = ("figure", "table", "equation", "align")


def traced(
    lines: Sequence[str],
    text: str,
    synctex: tuple[int, int],
    defined: Sequence[Sequence[str]] = (),
    named: Sequence[int] = (),
) -> range_choice.Traced:
    """trace_range over lines for a drag that printed text, SyncTeX naming the lines synctex, and named for what the
    drag printed."""
    weights = pick_source.TokenCache().weights(text, lines, ("d.tex", 1, 1))
    called = tex_macros.macro_calls(lines, synctex, defined)
    found = range_choice.trace_range(
        weights, lines, synctex, ENVS, tex_words.printed_words(text), called=called, named=named
    )
    assert found is not None
    return found


class MacroWords(unittest.TestCase):
    """What a macro prints counts for the line that calls it."""

    SENTENCE = (
        r"\documentclass{article}",
        r"\newcommand{\plantname}{Heron Marsh Pilot Plant}",
        r"\begin{document}",
        "Copper pipes carry the brine to the well.",
        "",
        r"Measurements at the \plantname{} started early in the season.",
        "",
        r"\plantname",
        r"\end{document}",
    )

    def test_a_name_a_macro_prints_in_a_sentence_is_picked_at_the_sentence(self):
        """A drag on the name alone and on the name with the words around it: the sentence, not the definition."""
        for text in ("Heron Marsh Pilot Plant", "the Heron Marsh Pilot Plant started early"):
            with self.subTest(text=text):
                found = traced(self.SENTENCE, text, (6, 6))
                self.assertEqual((found.via, found.lo, found.hi, found.weak), ("synctex", 6, 6, False))
                self.assertEqual(found.score, 1.0)

    def test_a_macro_alone_on_its_line_is_picked_at_its_definition(self):
        """A line that prints nothing but a macro is no text to edit: the definition holds it."""
        found = traced(self.SENTENCE, "Heron Marsh Pilot Plant", (8, 8))
        self.assertEqual((found.via, found.raw_lo, found.raw_hi), ("text", 2, 2))

    LONE = (
        r"\newcommand{\plantname}{Heron Marsh Pilot Plant}",
        r"\begin{document}",
        "Copper pipes carry the brine to the well.",
        "",
        r"\plantname",
        "",
        "Another remark ends this page.",
        "",
        r"\section{\plantname}",
        "The well is deep and the water is cold.",
        r"\begin{itemize}",
        r"\item Copper works on the hill",
        r"\item \plantname",
        r"\item Another mill by the river",
        r"\end{itemize}",
        r"\end{document}",
    )

    def test_a_macro_that_stands_alone_is_picked_at_its_definition_however_far_the_drag_reaches(self):
        """A box a few points wider than the name takes the paragraph beside it into SyncTeX's range. The text the name
        stands in - its own line, a heading, an item - prints nothing else, and the paragraph printed nothing dragged."""
        table = (r"\begin{tabular}{lr}", r"Boiler & 41.27 \\", r"Chiller & 63.85 \\", r"\end{tabular}")
        calling = r"The visit to \plantname{} ended early."
        for name, lines, synctex in (
            ("the line itself", self.LONE, (5, 5)),
            ("the paragraph below", self.LONE, (5, 7)),
            ("the paragraphs around", self.LONE, (3, 7)),
            ("a heading", self.LONE, (9, 9)),
            ("a heading and its text", self.LONE, (9, 10)),
            ("an item", self.LONE, (13, 13)),
            ("an item and the next", self.LONE, (13, 14)),
            ("a table below", (*self.LONE[:6], *table, *self.LONE[6:]), (5, 10)),
            ("a paragraph that calls it too", (*self.LONE[:6], calling, *self.LONE[7:]), (5, 7)),
            ("two paragraphs, one calling it too", (*self.LONE[:6], calling, *self.LONE[7:]), (3, 7)),
        ):
            with self.subTest(name):
                found = traced(lines, "Heron Marsh Pilot Plant", synctex)
                self.assertEqual((found.via, found.raw_lo, found.raw_hi), ("text", 1, 1))
                self.assertEqual((found.score, found.weak, found.split), (1.0, False, None))

    def test_the_paragraph_that_calls_a_macro_is_picked_beside_a_line_where_it_stands_alone(self):
        """The name on a line of its own above the sentence that is dragged, which calls the macro as well."""
        lines = (*self.LONE[:6], r"The visit to \plantname{} ended early.", *self.LONE[7:])
        found = traced(lines, "The visit to Heron Marsh Pilot Plant ended early.", (5, 7))
        self.assertEqual((found.via, found.raw_hi, found.hi, found.weak), ("synctex", 7, 7, False))

    def test_the_sentence_that_calls_a_macro_is_picked_without_the_paragraph_beside_it(self):
        """A box a few points taller than the name in a sentence takes in the paragraph above, which prints nothing
        dragged."""
        found = traced(self.SENTENCE, "Heron Marsh Pilot Plant", (4, 6))
        self.assertEqual((found.via, found.lo, found.hi, found.weak), ("synctex", 6, 6, False))

    def test_a_paragraph_that_calls_a_symbol_is_not_the_drags_because_a_figure_stands_above_it(self):
        """What a line closes is read with it from where it opened, and a line that draws a picture never goes. The
        words of a symbol with a subscript close nothing: the paragraph that calls one is dropped from a drag on the
        paragraph above it, whatever stands further up."""
        for symbol in (
            r"M_{\rm hdr}",
            r"\ensuremath{M_{\rm hdr}}",
            r"\dot{Q}_{\mathrm{heat}}",
            r"c_{p,\mathrm{water}}^{2}",
            r"x_{\{a\}}",
        ):
            lines = (
                r"\newcommand{\level}{%s}" % symbol,
                r"\begin{figure}",
                r"\includegraphics{plant}",
                r"\end{figure}",
                "",
                "Copper pipes carry the brine to the well.",
                "",
                r"The bound \level{} is fixed by the maker.",
            )
            with self.subTest(symbol=symbol):
                found = traced(lines, "Copper pipes carry the brine to the well.", (6, 8))
                self.assertEqual((found.via, found.lo, found.hi, found.score), ("synctex", 6, 6, 1.0))

    def test_a_symbol_prints_its_text_and_that_text_with_its_scripts_set_against_it(self):
        """A page's words are read either way, so a line is lent both. Only a script's own braces are left out, and what
        follows a script is a word of its own. A text without a script is lent once."""
        for symbol, printed in (
            ("Heron Marsh", "Heron Marsh"),
            (r"M_{\rm hdr}", r"M_{\rm hdr} Mhdr"),
            (r"\ensuremath{M_{\rm hdr}}", r"\ensuremath{M_{\rm hdr}} \ensuremath{Mhdr}"),
            ("T_{in}T_{out} total", "T_{in}T_{out} total Tin Tout total"),
        ):
            with self.subTest(symbol=symbol):
                called = tex_macros.macro_calls(
                    (r"\newcommand{\level}{%s}" % symbol, "", r"The \level{} is low."), (3, 3)
                )
                self.assertEqual(called.prose, {3: printed})

    def test_no_text_is_at_the_middle_of_a_drag_whose_points_are_unread(self):
        """A caller that knows only SyncTeX's range has every text of it stand on its own words and macros."""
        lines = (*self.LONE[:6], r"The visit to \plantname{} ended early.", *self.LONE[7:])
        found = tex_macros.calling_lines(lines, (5, 9))
        self.assertEqual(
            {number: (caller.stands, caller.middle) for number, caller in found.items()},
            {5: ("alone", False), 7: ("prose", False), 9: ("alone", False)},
        )

    def test_a_range_past_the_end_of_the_file_calls_nothing(self):
        """A file cut short since a build that kept no record of its lines: SyncTeX's numbers are past its end."""
        self.assertEqual(tex_macros.calling_lines(self.LONE, (len(self.LONE) + 40, len(self.LONE) + 44)), {})

    def test_a_macro_on_a_source_line_of_its_own_within_a_sentence_is_a_word_of_the_sentence(self):
        """What stands alone is a text, not a line: a paragraph broken over lines, one of which is the macro."""
        lines = (*self.LONE[:4], "Measurements at the", r"\plantname", "started early in the season.", "")
        for text in ("Heron Marsh Pilot Plant", "at the Heron Marsh Pilot Plant started"):
            with self.subTest(text=text):
                found = traced(lines, text, (6, 6))
                self.assertEqual((found.via, found.lo <= 6 <= found.hi, found.weak), ("synctex", True, False))

    def test_a_text_ends_at_a_break_set_after_or_within_its_group(self):
        """A title page sets each of its lines in a group of its own and breaks it with \\par or \\\\ before or after the
        closing brace. The name on one of them stands alone, however its neighbors are worded."""
        for line in (
            r"{\Large \plantname \par}",
            r"{\Large \plantname}\par",
            r"{\Large\bfseries{\plantname\par}} % the site",
            r"{\Large \plantname}\\",
            r"{\Large \plantname \\[2mm]}",
            r"{\Large \plantname}\\*[2mm]",
        ):
            ending = line[line.index("plantname") + 9 :].removesuffix(" % the site")
            lines = (
                self.LONE[0],
                r"\begin{titlepage}",
                r"{\Large Notes on the brine" + ending,
                line,
                r"{\large kept by Alice Kim" + ending,
                r"\end{titlepage}",
            )
            for synctex in ((4, 4), (4, 5)):
                with self.subTest(line=line, synctex=synctex):
                    found = traced(lines, "Heron Marsh Pilot Plant", synctex)
                    self.assertEqual((found.via, found.raw_lo, found.raw_hi, found.weak), ("text", 1, 1, False))
        broken = (self.LONE[0], "", r"Measurements at the \& \verb|\\|", r"\plantname", "started early.", "")
        found = traced(broken, "Heron Marsh Pilot Plant", (4, 4))
        self.assertEqual((found.via, found.raw_lo), ("synctex", 4), "no break ends the line above")

    def test_a_macro_stands_alone_only_where_no_letter_or_digit_is_printed_beside_it(self):
        """A short word, a number or a run-in label makes the line that calls the macro the text to edit. A key, a file,
        a length or a color is an argument that nothing prints."""
        for line, alone in (
            (r"\noindent\textbf{Keywords:} \plantname", False),
            (r"\section{The \plantname}", False),
            (r"\caption{\plantname{} 2024}", False),
            (r"No. 7, \plantname", False),
            (r"\item[A] \plantname", False),
            (r"가 \plantname", False),
            (r"\hspace{1cm}at \plantname", False),
            (r"\section{\plantname}\label{plant}", True),
            (r"\hyperref[plant]{\plantname}\label{sec:plant}", True),
            (r"\textbf{\plantname}, % the site", True),
            (r"\includegraphics[width=.4\linewidth]{plan.pdf} \plantname", True),
            (r"\vspace{1.5cm}\vskip 2pt plus 1pt \plantname", True),
            (r"{\color{blue}\fontsize{14}{17}\selectfont \plantname}", True),
            (r"\setlength{\parindent}{0pt}\textcolor{gray}{\plantname}", True),
        ):
            lines = (self.LONE[0], "Copper pipes carry the brine.", "", line, "", "Another remark.")
            with self.subTest(line=line):
                found = traced(lines, "Heron Marsh Pilot Plant", (4, 4))
                self.assertEqual((found.via, found.raw_lo), ("text", 1) if alone else ("synctex", 4))

    def test_a_table_kept_in_a_macro_is_picked_where_it_is_written(self):
        """A short macro that holds a whole table, called on a line with a caption or a word before it: a drag on a row
        is on the definition's row, not on the line that calls it."""
        lines = (
            r"\newcommand{\resulttable}{%",
            r"\begin{tabular}{lrrr}",
            r"Policy & Energy & Cost & Peak \\",
            r"Baseline & 41.27 & 12.63 & 3.41 \\",
            r"Storage & 63.85 & 19.48 & 2.75 \\",
            r"\end{tabular}}",
            r"\begin{document}",
            r"\begin{table}[h]\centering\caption{Yearly results.}\resulttable\end{table}",
            "",
            r"Results: \resulttable",
            r"\end{document}",
        )
        for line in (8, 10):
            with self.subTest(line=line):
                found = traced(lines, "Baseline 41.27 12.63 3.41", (line, line))
                self.assertEqual((found.via, found.raw_lo, found.raw_hi, found.weak), ("text", 4, 4, False))

    def test_a_drag_is_told_from_a_header_by_the_words_beside_it(self):
        """stands_beside: a paragraph, an item or a table that calls the dragged macro writes a word of its own in the
        drag or beside it; a formula has no word to look for, and a page whose words are unread tells nothing."""
        lines = (
            r"Measurements at the \plantname",
            r"were taken in \emph{spring} (see \ref{tab:heat}).",
            "",
            r"\begin{equation}",
            r"  \Mhdr = 3 \text{limit}",
            r"\end{equation}",
            "",
            "The margin is given by",
            r"\[",
            r"  \Mhdr = 3 \text{limit}",
            r"\]",
            r"$$ \Mhdr = 3 \text{limit} $$",
            "over the winter.",
        )
        for lo, hi, beside, told in (
            (9, 11, "Heron Marsh", True),
            (11, 11, "Heron Marsh", True),
            (12, 12, "Heron Marsh", True),
            (8, 11, "Heron Marsh limit", False),
            (8, 11, "margin Heron Marsh", True),
            (1, 1, "Measurements at the Heron Marsh", True),
            (1, 1, "Heron Marsh SPRING", True),
            (1, 1, "Heron Marsh 12", False),
            (2, 2, "tab heat emph ref", False),
            (1, 1, "", True),
            (4, 6, "Heron Marsh", True),
        ):
            with self.subTest(beside=beside, lo=lo):
                self.assertEqual(range_choice.stands_beside(lines, lo, hi, beside), told)

    EQUATION = (
        r"\begin{document}",
        "The best policy keeps the ground warm.",
        r"\begin{equation}",
        r"  \OracleMargin(s) = \max \Mhdr(s) - \Tref",
        r"\end{equation}",
        r"\end{document}",
    )
    MACROS = (
        r"\newcommand{\Mhdr}{M_{\rm hdr}}",
        r"\newcommand{\OracleMargin}{M_\mathrm{oracle}}",
        r"\newcommand\Tref{T^{\text{ref}}}",
    )

    def test_symbols_from_macros_are_picked_at_the_equation(self):
        """SyncTeX names a display by its \\end line. The page prints a symbol and its subscript as one word (Moracle),
        which no line spells, and the macros may be defined in the same file or in another."""
        printed = "Moracle (s) = max Mhdr (s) - Tref (1)"
        for lines, defined in ((self.EQUATION, [self.MACROS]), ((*self.MACROS, *self.EQUATION), [])):
            with self.subTest(defined=len(defined)):
                end = lines.index(r"\end{equation}") + 1
                found = traced(lines, printed, (end, end), defined)
                self.assertEqual((found.via, found.lo, found.hi, found.weak), ("synctex", end - 2, end, False))
                self.assertEqual(found.score, 1.0)

    def test_a_box_around_an_equation_of_macros_stays_on_it_beside_another_text(self):
        """SyncTeX names the equation by its \\end line, which is read as it is written: the text the macros print is
        words of that line and does not hide that the equation ends there. A text beside it may call the same macro."""
        equation = (r"\begin{equation}", r"  \OracleMargin = \Mhdr", r"\end{equation}")
        below = (r"\subsection{Results}", r"\subsection{Bound on \OracleMargin}", r"At \plantname{} it is so.")
        for beside in below:
            lines = [*self.MACROS, self.SENTENCE[1], "", *equation, "", beside, "", "Other words."]
            with self.subTest(below=beside):
                found = traced(lines, "Moracle = Mhdr (1)", (8, 11), named=(8,))
                self.assertEqual((found.via, found.lo, found.hi, found.weak), ("synctex", 6, 8, False))
        lines = [*self.MACROS, "", r"The bound \OracleMargin{} is fixed.", "", *equation, "", "Other words."]
        found = traced(lines, "Moracle = Mhdr (1)", (5, 9), named=(9,))
        self.assertEqual((found.via, found.lo, found.hi, found.weak), ("synctex", 7, 9, False))

    def test_a_box_that_printed_a_name_from_a_macro_beside_an_equation_is_not_on_the_equation_alone(self):
        """The name is a word of the line that calls it, and the equation does not hold it."""
        equation = (r"\begin{equation}", r"  \OracleMargin = \Mhdr", r"\end{equation}")
        lines = [*self.MACROS, self.SENTENCE[1], "", *equation, "", r"At \plantname{} it is so.", "", "Other words."]
        printed = "Moracle = Mhdr (1) Heron Marsh Pilot Plant"
        self.assertEqual(traced(lines, printed, (8, 10), named=(8,)), traced(lines, printed, (8, 10)))

    def test_a_formula_between_brackets_is_a_display_as_an_environment_is(self):
        """SyncTeX names \\[ ... \\] and $$ ... $$ by the line that closes them, whose body calls the symbols; on one
        line of the source, that line. A formula prints no letter of its own and is the place to edit all the same."""
        body = r"  \OracleMargin(s) = \max \Mhdr(s) - \Tref"
        printed = "Moracle (s) = max Mhdr (s) - Tref"
        for opened, closed in ((r"\[", r"\]"), ("$$", "$$,"), (r"\[ \quad", r"\quad \]")):
            lines = [*self.MACROS, "The margin is given by", opened, body, closed, "over the winter.", ""]
            for synctex in ((7, 7), (6, 8), (5, 5)):
                with self.subTest(opened=opened, synctex=synctex):
                    found = traced(lines, printed, synctex)
                    self.assertEqual((found.via, found.lo <= 6 <= found.hi, found.weak), ("synctex", True, False))
                    self.assertEqual(found.score, 1.0)
            self.assertEqual([tex_macros.formula_spans(lines, n, n) for n in (4, 6, 8)], [[], [(5, 7)], []])
        for line in (r"\[ \OracleMargin = \Mhdr \]", r"$$ \OracleMargin = \Mhdr $$. % the bound"):
            with self.subTest(line=line):
                found = traced([*self.MACROS, "", line, "", "Nothing else was seen."], "Moracle = Mhdr", (5, 5))
                self.assertEqual((found.via, found.raw_lo, found.raw_hi, found.score), ("synctex", 5, 5, 1.0))

    def test_a_macro_that_holds_text_of_the_manuscript_is_told_from_a_name(self):
        """Rows, items, a paragraph or a sentence written in a macro are read at the definition; a name, a symbol and a
        matrix, whose rows are its own environment's or argument's, are words of the line that calls the macro."""
        for text, held in (
            (r"$\Qt$ & Heat transfer rate \\ $\Tr$ & Return temperature \\", True),
            (r"Heat & Power", True),
            (r"\item First finding \item Second finding", True),
            (r"First.\par Second.", True),
            ("The tank keeps the outlet within a narrow band while the pump rests for the whole night", True),
            ("The tank stays warm.", True),
            (r"\textbf{The tank stays warm.}", True),
            ("제안한 제어는 온도를 좁은 범위에 둔다.", True),
            ("제안한 제어", False),
            ("Heron, Marsh, et al.", False),
            ("Heron Marsh Works Inc.", False),
            ("Heron Marsh Works Corp.", False),
            ("Copper Ltd.", False),
            ("approx.", False),
            (r"\begin{tabular}{lr} Boiler & 41.27 \\ \end{tabular}", True),
            (r"\begin{array}{cc} a & b \\ c & d \end{array}", False),
            ("Heron Marsh Pilot Plant", False),
            (r"\mathbf{K}_{\mathrm{cond}}", False),
            (r"\begin{pmatrix} k_a & k_b \\ k_c & k_d \end{pmatrix}", False),
            (r"\sum_{\substack{a \\ b}} x \& y", False),
            (r"\textbf{#1}} & \end{pmatrix}", True),
        ):
            with self.subTest(text=text):
                self.assertEqual(tex_macros.Macro("\\m", text, 1, 1).holds_text(), held)

    def test_every_way_to_define_a_macro_is_read(self):
        """The commands that define one, a name in braces or bare, arguments with a default, a text over two lines, and
        the lines the definition takes; what is commented out or left open defines nothing."""
        lines = [
            r"\newcommand{\aa}{one}",
            r"\renewcommand*\bb[2][x{]}]{two #1}",
            r"\DeclareMathOperator*{\cc}{three}",
            r"\NewDocumentCommand{\dd}{O{a} m}{four",
            r"  {five}}\gdef\ee#1{six}",
            r"% \newcommand{\gone}{no}",
            r"\providecommand{\open}{never closed",
        ]
        codes = ["" if line.startswith("%") else line for line in lines]
        found = [(m.name, " ".join(m.text.split()), m.lo, m.hi) for m in tex_macros.macros_of(codes)]
        self.assertEqual(
            found,
            [
                (r"\aa", "one", 1, 1),
                (r"\bb", "two #1", 2, 2),
                (r"\cc", "three", 3, 3),
                (r"\dd", "four {five}", 4, 5),
                (r"\ee", "six", 5, 5),
            ],
        )

    @given(
        st.lists(st.tuples(st.integers(0, 5), st.lists(st.integers(0, 5), max_size=4)), max_size=8),
        st.lists(st.integers(0, 5), max_size=3),
    )
    def test_the_macros_a_line_reaches_are_each_read_once(self, definitions, called):
        """Macros that call one another, in circles too: what a line prints is every definition of each macro it
        reaches through calls, each once."""
        name = "abcdef".__getitem__
        macros = [
            tex_macros.Macro("\\" + name(own), "".join("\\%s " % name(c) for c in calls) + "w%d" % i, i + 1, i + 1)
            for i, (own, calls) in enumerate(definitions)
        ]
        reached = set(called)
        while more := {c for own, calls in definitions if own in reached for c in calls} - reached:
            reached |= more
        found = tex_macros.macros_called("".join("\\%s " % name(c) for c in called), macros)
        self.assertCountEqual(
            [m.lo for m in found], [i + 1 for i, (own, _) in enumerate(definitions) if own in reached]
        )

    @given(st.lists(st.text(alphabet="\\{}[]# def%newcommand\u00e9", max_size=40), max_size=6))
    def test_any_text_defines_macros_within_its_lines(self, lines):
        """Any lines give definitions whose lines are lines of the file, never an error."""
        for macro in tex_macros.macros_of(lines):
            self.assertTrue(1 <= macro.lo <= macro.hi <= len(lines), macro)


class MacroFile(Base):
    """A manuscript that keeps its macros in macros.tex, read in the preamble of main.tex."""

    MAIN = (
        "\\documentclass{article}\n\\input{macros}\n\\begin{document}\n"
        "The margin \\Mhdr and the bound \\Mref are fixed.\n\nBoth \\Mhdr and \\Mref change.\n\n"
        "\\begin{equation}\n  \\Mhdr = \\Mref + 1\n\\end{equation}\n\n"
        "Measurements at the \\plantname{} started early.\n\nThe sparrows started early as well.\n\\end{document}\n"
    )
    MACROS = (
        "\\newcommand{\\Mhdr}{M_{\\rm hdr}}\n\\newcommand{\\Mref}{M_{\\rm ref}}\n"
        "\\newcommand{\\plantname}{Heron Marsh Plant}\n"
    )

    ROWS = (
        "\\newcommand{\\Qt}{Q_{\\rm t}}\n"
        "\\newcommand{\\symbolrows}{%\n"
        "  $\\Qt$ & Transfer rate of the exchanger & kilowatt \\\\\n"
        "  $\\dot m$ & Circulation through the borehole & gram \\\\\n"
        "}\n"
    )

    BOX = (10.0, 20.0, 150.0, 60.0)

    def picked(self, line, text, main=MAIN, macros=MACROS, words=(), box=BOX):
        """The file name, via and default lines of a drag that printed text on a page of words, SyncTeX naming line, or
        the first and last line of a range, of main.tex for it; a list gives the line it names for each of the box's
        four rows of points, or for each of the five points of a row. score and split keep the answer's."""
        self.main.write_text(main, encoding="utf-8")
        (self.src / "macros.tex").write_text(macros, encoding="utf-8")
        D = ps.APP.docs[0]
        named = str(D.build / "main.tex")

        def point(_pdf, _page, x, y):
            """The line of the point at x in the row at y."""
            row = line[int(4 * (y - box[1]) / (box[3] - box[1]))]
            return named, row[int(5 * (x - box[0]) / (box[2] - box[0]))] if isinstance(row, tuple) else row

        lo, hi = line if isinstance(line, tuple) else (line, line)
        asked = (
            mock.patch.object(pick_source, "synctex_edit", point)
            if isinstance(line, list)
            else mock.patch.object(pick_source, "by_synctex", return_value=(named, lo, hi))
        )
        request = location_input.PickRequest(D.dir / "pages", 1, box, (600.0, 800.0), None)
        with (
            asked,
            mock.patch.object(pick_source, "region_text", return_value=text),
            mock.patch.object(pick_source.PageWordsCache, "read", return_value=tuple(words)),
        ):
            got = pick_resolve.pick(D, request, ps.APP.location_service.context())
        assert isinstance(got, pick_resolve.Picked), got
        self.score, self.split = got.traced.score, got.traced.split
        return got.file.name, got.traced.via, got.traced.lo, got.traced.hi

    def test_an_equation_of_symbols_from_the_file_is_picked_at_the_equation(self):
        """Its symbols are too common in main.tex to weigh, and macros.tex names each on the line that defines it: the
        definitions of what the equation calls are no place for it."""
        self.assertEqual(self.picked(10, "Mhdr = Mref + 1 (1)"), ("main.tex", "synctex", 8, 10))

    def test_a_box_around_an_equation_of_symbols_from_the_file_stays_on_it_beside_a_sentence(self):
        """The box reaches the white space around the equation, for which SyncTeX names the sentence above or below it,
        and names the \\end line for all that the box prints: also when the answer is found again with macros.tex."""
        with mock.patch.object(pick_source, "named_lines", return_value={10}):
            for synctex in ((6, 10), (10, 12), (4, 12)):
                with self.subTest(synctex=synctex):
                    self.assertEqual(self.picked(synctex, "Mhdr = Mref + 1 (1)"), ("main.tex", "synctex", 8, 10))
            # A sentence that holds the word a symbol prints takes the drag until macros.tex is read.
            main = self.MAIN.replace("The sparrows started", "The moracle of sparrows started").replace(
                "Mref + 1", "Mbig"
            )
            macros = self.MACROS + "\\newcommand{\\Mbig}{m_{\\rm oracle}}\n"
            for synctex in ((6, 10), (10, 12), (4, 12)):
                with self.subTest(synctex=synctex, read="again"):
                    got = self.picked(synctex, "Mhdr = moracle (1)", main, macros)
                    self.assertEqual(got, ("main.tex", "synctex", 8, 10))

    def test_a_sentence_with_a_name_from_the_file_is_picked_at_the_sentence(self):
        """The name's words are in no line of main.tex, and another sentence shares the words around it."""
        self.assertEqual(self.picked(12, "Heron Marsh Plant started early"), ("main.tex", "synctex", 12, 12))
        self.assertEqual(self.picked(12, "Heron Marsh Plant"), ("main.tex", "synctex", 12, 12))
        self.assertEqual(self.score, 1.0)

    def test_a_row_written_in_a_macro_is_picked_where_it_is_written(self):
        """A table whose body is one macro: a drag on a row is a drag on the row's words, which stand in the macro's
        file, however the calling lines are laid out - on one line, alone in the table, under a header row, or in a
        float with a heading of its own. The header row is the calling table's."""
        table = "\\begin{tabular}{@{}lp{0.5\\columnwidth}l@{}}"
        head = "\\documentclass{article}\n\\input{macros}\n\\begin{document}\n"
        for name, body, line in (
            ("one line", table + "\\symbolrows\\end{tabular}\n", 4),
            ("a group", "\\begingroup\\small" + table + "\\symbolrows\\end{tabular}\\endgroup\n", 4),
            ("alone", "\\noindent" + table + "\n\\symbolrows\n\\end{tabular}\n", 6),
            ("a header", table + "\nSymbol & Meaning & Unit \\\\\n\\symbolrows\n\\end{tabular}\n", 7),
            (
                "a float",
                "\\begin{table*}[t]\n\\small\n\\noindent\\textbf{Nomenclature}\\par\n"
                + table
                + "\n\\symbolrows\n\\end{tabular}\n\\end{table*}\n",
                9,
            ),
        ):
            with self.subTest(name=name):
                main = head + body + "\\end{document}\n"
                got = self.picked(line, "m Circulation through the borehole gram", main, self.ROWS)
                self.assertEqual(got[:2], ("macros.tex", "text"))
                self.assertTrue(got[2] <= 4 <= got[3], got)
        main = f"{head}{table}\nSymbol & Meaning & Unit \\\\\n\\symbolrows\n\\end{{tabular}}\n\\end{{document}}\n"
        got = self.picked(7, "Symbol Meaning Unit", main, self.ROWS)
        self.assertEqual(got[:3], ("main.tex", "text", 5))

    def test_a_sentence_written_in_a_macro_is_picked_where_it_is_written(self):
        """An abstract kept in a macro and called after a heading on the same line: the words are the macro's."""
        main = (
            "\\documentclass{article}\n\\input{macros}\n\\begin{document}\n"
            "\\textbf{Summary.} \\summarytext\n\\end{document}\n"
        )
        macros = (
            "\\newcommand{\\summarytext}{The tank keeps the outlet within a narrow band\n"
            "while the pump rests for the whole night and starts again before dawn.}\n"
        )
        got = self.picked(4, "while the pump rests for the whole night", main, macros)
        self.assertEqual(got[:2], ("macros.tex", "text"))

    def test_a_row_right_below_the_definition_of_a_name_it_calls_is_picked_where_it_is_written(self):
        """macros.tex defines a unit and, on the next line, rows that print it. The calling table prints the unit in a
        row of its own, so the unit is that row's word, but the dragged row's other words are the definition's."""
        macros = (
            "\\newcommand{\\kw}{kilowatt}\n"
            "\\newcommand{\\rows}{Boiler & Heat transfer & \\kw \\\\\nTank & Volume of water & liter \\\\\n}\n"
        )
        main = (
            "\\documentclass{article}\n\\input{macros}\n\\begin{document}\n\\begin{tabular}{lll}\n"
            "Symbol & Meaning & Unit \\\\\n\\rows\nOther & Something & \\kw \\\\\n\\end{tabular}\n\\end{document}\n"
        )
        got = self.picked(6, "Boiler Heat transfer kilowatt", main, macros)
        self.assertEqual(got[:2], ("macros.tex", "text"))
        self.assertTrue(got[2] <= 2 <= got[3], got)
        self.assertEqual(self.picked(8, "kilowatt", main, macros)[0], "main.tex")

    def test_a_table_kept_in_a_macro_file_is_picked_there(self):
        """A short macro of the file holds a whole table; the line that calls it has a word before it."""
        macros = (
            "\\newcommand{\\resulttable}{%\n\\begin{tabular}{lrr}\nPolicy & Energy & Cost \\\\\n"
            "Baseline & 41.27 & 12.63 \\\\\n\\end{tabular}}\n"
        )
        main = "\\documentclass{article}\n\\input{macros}\n\\begin{document}\nResults: \\resulttable\n\\end{document}\n"
        got = self.picked(4, "Baseline 41.27 12.63", main, macros)
        self.assertEqual(got[:2], ("macros.tex", "text"))
        self.assertTrue(got[2] <= 4 <= got[3], got)

    def test_a_name_that_stands_alone_is_picked_in_the_file_that_defines_it(self):
        """main.tex holds none of the name's words, and SyncTeX's range runs on into the paragraph below the name."""
        main = (
            "\\documentclass{article}\n\\input{macros}\n\\begin{document}\nCopper pipes carry the brine.\n\n"
            "\\plantname\n\nAnother remark ends this page.\n\\end{document}\n"
        )
        for span in (6, (6, 8), (4, 8)):
            with self.subTest(span=span):
                self.assertEqual(self.picked(span, "Heron Marsh Plant", main)[:2], ("macros.tex", "text"))

    def test_a_macro_the_line_does_not_call_is_no_place_to_go(self):
        """The macro file is read for the name the sentence calls. Rows kept in another of its macros hold the drag's
        words too, and nothing on the line prints them."""
        macros = self.MACROS + "\\newcommand{\\oldrows}{Boiler & Circulation & kilowatt \\\\}\n"
        self.assertEqual(self.picked(12, "Boiler Circulation kilowatt", macros=macros)[0], "main.tex")

    def test_a_name_defined_beside_the_line_where_it_stands_alone_is_picked_there_without_a_warning(self):
        """The macro file writes the same name in a macro of its own, which no line SyncTeX names calls."""
        main = (
            "\\documentclass{article}\n\\input{macros}\n\\newcommand{\\sitename}{Heron Marsh Plant}\n"
            "\\begin{document}\nCopper pipes carry the brine.\n\n\\sitename\n\n\\Mhdr\n\\end{document}\n"
        )
        got = self.picked((5, 7), "Heron Marsh Plant", main)
        self.assertEqual((got[:2], self.split), (("main.tex", "text"), None))

    def row(self, top, text, left=20.0):
        """The words of text on one row of the page, from the left of the box when left is not given."""
        return [
            pick_source.PageWord(left + 45 * k, top, left + 40 + 45 * k, top + 10, w)
            for k, w in enumerate(text.split())
        ]

    def test_a_title_kept_in_a_macro_is_picked_there_though_the_drag_takes_in_the_author(self):
        """SyncTeX names \\maketitle and the end of a short document for the block. A sentence between the two calls the
        same macro, and none of its words is beside the drag."""
        main = (
            "\\documentclass{article}\n\\input{macros}\n\\title{\\plantname}\n\\author{Alice Kim}\n\\begin{document}\n"
            "\\maketitle\nCopper pipes carry the brine.\n\nThe visit to \\plantname{} ended early.\n\n"
            "Nothing else was seen.\n\\end{document}\n"
        )
        words = [*self.row(25.0, "Heron Marsh Plant"), *self.row(45.0, "Alice Kim"), *self.row(75.0, "The visit to")]
        got = self.picked((6, 12), "Heron Marsh Plant Alice Kim", main, words=words)
        self.assertEqual(got[:2], ("macros.tex", "text"))
        inline = main.replace("\\input{macros}\n", self.MACROS.splitlines(keepends=True)[2])
        got = self.picked((6, 12), "Heron Marsh Plant Alice Kim", inline, words=words)
        self.assertEqual((got[0], got[1], got[2] <= 2 <= got[3] < 9), ("main.tex", "text", True))

    def test_a_page_header_is_not_the_line_that_prints_the_same_name(self):
        """SyncTeX names a header for the line TeX was reading when it put the page out: here a sentence that calls the
        macro the header prints. No word beside the drag is the sentence's, so the name is its definition's; with one
        word of it on the same row, or on the next where the name ends a row, the sentence is the answer."""
        name = self.row(30.0, "Heron Marsh Plant")
        far = self.row(70.0, "Measurements")
        inline = self.MAIN.replace("\\input{macros}\n", self.MACROS)
        for words, main, line, answer in (
            ([*name, *far], self.MAIN, 12, ("macros.tex", "text")),
            ([*name, *far], inline, 14, ("main.tex", "text")),
            (
                [*name, pick_source.PageWord(160.0, 30.0, 200.0, 40.0, "started")],
                self.MAIN,
                12,
                ("main.tex", "synctex"),
            ),
            (
                [*self.row(48.0, "Heron Marsh Plant"), *self.row(61.0, "started")],
                self.MAIN,
                12,
                ("main.tex", "synctex"),
            ),
        ):
            with self.subTest(answer=answer, beside=words[-1].text):
                self.assertEqual(self.picked(line, "Heron Marsh Plant", main, words=words)[:2], answer)

    BESIDE = (
        "\\documentclass{article}\n\\input{macros}\n\\begin{document}\nAt the \\plantname{} we sat for a day.\n\n"
        "\\plantname\n\nThe \\plantname{} closed in autumn.\n\n\\sitename\n\\end{document}\n"
    )

    def test_of_texts_that_call_one_macro_the_drag_is_on_the_one_at_its_middle(self):
        """The name on a line of its own between two sentences that call it as well, and each sentence. A box drawn a few
        points too large has its first and last row of points in the texts above and below, and LuaTeX scatters a point
        of any row."""
        alone, above, below = ("macros.tex", "text"), ("main.tex", "synctex", 4), ("main.tex", "synctex", 8)
        for rows, answer in (
            ([4, 6, 6, 8], alone),
            ([4, 6, 6, 6], alone),
            ([6, 6, 6, 8], alone),
            ([4, 7, 7, 8], alone),
            ([4, (6, 6, 6, 6, 10), (4, 6, 6, 6, 6), 8], alone),
            ([4, 4, 4, 6], above),
            ([6, 8, 8, 8], below),
            ([6, 9, 9, 10], below),
        ):
            with self.subTest(rows=rows):
                got = self.picked(rows, "Heron Marsh Plant", self.BESIDE)
                self.assertEqual(got[: len(answer)], answer)
                self.assertEqual((self.score, self.split), (1.0, None))

    def test_a_heading_and_the_paragraph_right_below_it_are_two_texts_at_the_middle(self):
        """No blank line ends the heading, so the paragraph's first line is none of it."""
        main = self.BESIDE.replace("\\plantname\n\nThe", "\\section{\\plantname}\nThe")
        self.assertEqual(self.picked([6, 7, 7, 7], "Heron Marsh Plant", main)[:3], ("main.tex", "synctex", 7))
        self.assertEqual(self.picked([6, 6, 6, 7], "Heron Marsh Plant", main)[:2], ("macros.tex", "text"))

    def test_a_drag_over_two_sentences_that_call_other_macros_is_on_both(self):
        """The middle is on one of them. Only a macro that both call is that one's."""
        main = self.BESIDE.replace("The \\plantname{} closed", "The \\millname{} closed")
        macros = self.MACROS + "\\newcommand{\\millname}{Copper Ridge Mill}\n"
        text = "At the Heron Marsh Plant we sat for a day. The Copper Ridge Mill"
        got = self.picked([4, 4, 4, 8], text, main.replace("\n\n\\plantname\n", "\n\n"), macros)
        self.assertEqual((*got, self.score), ("main.tex", "synctex", 4, 7, 1.0))

    def test_the_text_at_the_middle_is_found_again_in_a_file_edited_since_the_build(self):
        """Lines added above since: the lines SyncTeX names for the middle of the drag move with their text."""
        pages = ps.APP.docs[0].dir / "pages"
        pages.mkdir(parents=True, exist_ok=True)
        record = {"main.tex": built_source.text_lines(self.BESIDE.encode())}
        (pages / built_source.SOURCE_NAME).write_text(built_source.encode(record), encoding="utf-8")
        added = "\\begin{document}\nA remark added since.\n\nAnother one.\n\n"
        now = self.BESIDE.replace("\\begin{document}\n", added)
        self.assertEqual(self.picked([4, 6, 6, 8], "Heron Marsh Plant", now)[:2], ("macros.tex", "text"))
        self.assertEqual(self.picked([6, 8, 8, 8], "Heron Marsh Plant", now)[:3], ("main.tex", "synctex", 12))

    def test_a_formula_of_macros_alone_is_kept_beside_a_paragraph_that_writes_its_words(self):
        """A box a few points taller than the formula reaches the paragraph below it, which writes a word that one of
        the symbols prints. The formula's own line writes none, and it is the drag's all the same. No environment holds
        a formula between brackets, so the answer goes on to the paragraph where the range does."""
        macros = (
            "\\newcommand{\\Ff}{F_{\\rm feed}}\n\\newcommand{\\Tt}{T_{\\rm tank}}\n"
            "\\newcommand{\\cpw}{c_{p,\\mathrm{water}}}\n"
        )
        for opened, closed, further in (("\\begin{equation}", "\\end{equation}", 8), ("\\[", "\\]", 10)):
            main = (
                "\\documentclass{article}\n\\input{macros}\n\\begin{document}\n"
                "The sparrows started early.\n\n%s\n  \\Ff = \\Tt \\cpw\n%s\n\n"
                "Cold water leaves the well in spring.\n\\end{document}\n" % (opened, closed)
            )
            for rows, last in (([8, 8, 8, 10], further), ([4, 8, 8, 10], further), ([4, 8, 8, 8], 8)):
                with self.subTest(opened=opened, rows=rows):
                    got = self.picked(rows, "Ffeed = Ttank cp,water", main, macros)
                    self.assertEqual((*got, self.score), ("main.tex", "synctex", 6, last, 1.0))
        main = (
            "\\documentclass{article}\n\\newcommand{\\cpw}{c_{p,\\mathrm{water}}}\n\\begin{document}\n"
            "The sparrows started early.\n\n\\begin{equation}\n  F = T \\cpw\n\\end{equation}\n\n"
            "Cold water leaves the well in spring.\n\\end{document}\n"
        )
        got = self.picked([8, 10, 10, 10], "Cold water leaves the well", main)
        self.assertEqual(got, ("main.tex", "synctex", 10, 10), "the drag is on the paragraph")

    def test_a_row_that_holds_only_the_name_is_told_from_a_header_in_a_widely_spaced_manuscript(self):
        """A name broken over rows: the row dragged writes nothing but the name, and the sentence goes on in the row
        below it, further off than a word is tall but no further than the page's rows are. A header stands further off
        than that, and a page with too few rows to tell is read as one with none beside."""
        spaced = [self.row(62.0 + 27 * k, "started early in the season") for k in range(4)]
        right = [self.row(21.5 + 27 * k, "another column", 320.0) for k in range(5)]
        close = [self.row(top, "started early in the season") for top in (63.0, 75.0, 87.0, 99.0)]
        for name, top, words, answer in (
            ("double spacing", 35.0, spaced, ("main.tex", "synctex")),
            ("double spacing in two columns", 35.0, [*spaced, *right], ("main.tex", "synctex")),
            ("a gap below the first row", 45.0, close, ("main.tex", "synctex")),
            ("a header", 35.0, spaced[1:], ("macros.tex", "text")),
            ("a page of one row", 35.0, [self.row(89.0, "started")], ("macros.tex", "text")),
        ):
            words = [*self.row(top, "Heron Marsh Plant"), *(word for row in words for word in row)]
            with self.subTest(name):
                self.assertEqual(self.picked(12, "Heron Marsh Plant", words=words)[:2], answer)

    def test_a_header_of_one_word_that_no_line_of_the_file_holds_is_a_weak_match(self):
        """One word is too little for the text path to leave SyncTeX's line, so the answer says that it holds nothing
        of the drag."""
        words = self.row(30.0, "Ambergate")
        macros = "\\newcommand{\\plantname}{Ambergate}\n"
        inline = self.MAIN.replace("\\input{macros}\n", macros)
        self.assertEqual(self.picked(12, "Ambergate", inline, words=words)[:3], ("main.tex", "synctex", 12))
        self.assertEqual(self.score, 0.0)


class HeldShare(unittest.TestCase):
    """held_share: whether a drag can be on some lines at all."""

    def test_numbers_and_words_are_held_or_not(self):
        """Numbers count as whole numbers, words in any case and in pieces, commands and comments hold nothing, and a
        drag that printed neither has no share."""
        lines = [r"2020 & 63.85 & 19.48 \\", r"Seasonal \toprule % Boiler"]
        self.assertEqual(tex_words.held_share("2020 63.85", lines, 1, 1), 1.0)
        self.assertEqual(tex_words.held_share("63.8 9.48", lines, 1, 1), 0.0)
        self.assertEqual(tex_words.held_share("S EASONAL Boiler toprule", lines, 1, 2), 1 / 3)
        self.assertIsNone(tex_words.held_share("= ( x )", lines, 1, 2))

    def test_the_names_of_files_and_environments_are_no_words_held(self):
        """\\input{results} prints no "results", nor \\begin{table} a "table": a row of such words is in another file."""
        lines = [r"\input{results}", r"\begin{table}[t]", r"\include{method}"]
        self.assertEqual(tex_words.held_share("method results table", lines, 1, 3), 0.0)
        self.assertEqual(tex_words.held_share("method results", ["The method and its results"], 1, 1), 1.0)


MAIN = (
    "\\documentclass{article}\n\\usepackage{booktabs,tabularx}\n\\begin{document}\n"
    "\\input{intro}\n\\input{results}\n\\end{document}\n"
)
INTRO = "\\section{Introduction}\nThe storage tank supplies heat while the pump rests.\n"
RESULTS = "\n".join(
    (
        "\\section{Results}",
        "The control keeps the outlet within a narrow band.",
        "",
        "\\begin{table}[t]",
        "\\caption{Seasonal performance of the systems.}",
        "\\begin{tabularx}{\\linewidth}{%s}",
        "System & Heat & Power \\\\",
        "Boiler & 41.27 & 12.63 \\\\",
        "2020 & 63.85 & 19.48 \\\\",
        "\\end{tabularx}",
        "\\end{table}",
        "",
        "The control keeps the outlet within a narrow band again.",
        "",
    )
)


class HitsBeside(unittest.TestCase):
    """hits_beside: which words beside a box are asked, and where."""

    def asked(self, words, turned=None, box=(100.0, 100.0, 200.0, 110.0), hit=lambda _x, _y: ("other.tex", 1)):
        """The points SyncTeX is asked at for box, whose own points are in main.tex:6, each answered with hit: by
        default with a line that is not the box's."""
        points: list[tuple[float, float]] = []

        def point(_pdf, _page, x, y):
            """Record the point."""
            points.append((round(x, 3), round(y, 3)))
            return hit(x, y)

        with mock.patch.object(pick_source, "synctex_edit", point):
            hits = pick_source.hits_beside(Path("d.pdf"), 1, *box, words, turned, {("main.tex", 6)})
        self.assertEqual(hits, [got for got in (hit(x, y) for x, y in points) if got is not None])
        return points

    def test_the_two_nearest_words_on_each_side_are_asked(self):
        """Left and right of the box as well as above and below it; a word off to a corner is on no side."""
        level = [pick_source.PageWord(x, 102.0, x + 10.0, 108.0, "w") for x in (20, 50, 80, 210, 240, 270)]
        over = [pick_source.PageWord(140.0, y, 160.0, y + 6.0, "w") for y in (60, 75, 90, 114, 130, 146)]
        corner = [pick_source.PageWord(20.0, 90.0, 40.0, 96.0, "w")]
        self.assertEqual(
            self.asked([*level, *over, *corner]),
            [(150, 93), (150, 78), (150, 117), (150, 133), (85, 105), (55, 105), (215, 105), (245, 105)],
        )

    def test_only_above_and_below_is_asked_further_out_past_the_words_that_name_no_other_line(self):
        """A row of a table is as wide as the page and its cells name one line, so a side is no way out of it. A word
        SyncTeX has no line for says as little as one named for the box's own line."""
        level = [pick_source.PageWord(x, 102.0, x + 10.0, 108.0, "w") for x in (0, 20, 40, 60, 80)]
        over = [pick_source.PageWord(140.0, y, 160.0, y + 6.0, "w") for y in (30, 45, 60, 75, 90)]
        for own in (("main.tex", 6), None):
            with self.subTest(own=own):
                asked = self.asked([*level, *over], hit=lambda _x, y, own=own: ("other.tex", 1) if y < 60 else own)
                self.assertEqual(asked, [(150, 93), (150, 78), (150, 48), (85, 105), (65, 105)])

    def test_a_word_of_a_turned_page_is_asked_where_synctex_has_it(self):
        """SyncTeX's points are those of the page before its /Rotate."""
        word = pick_source.PageWord(140.0, 90.0, 160.0, 96.0, "w")
        turned = TurnedPage(PageFrame(800.0, 600.0, 90))
        x, y, _x, _y = turned.source_rect(150.0, 93.0, 150.0, 93.0)
        self.assertNotEqual((x, y), (150.0, 93.0))
        self.assertEqual(self.asked([word], turned), [(round(x, 3), round(y, 3))])


class MiddleLines(unittest.TestCase):
    """middle_lines: which of the points a box was sampled at say what its middle is on."""

    def test_the_middle_is_one_row_of_an_odd_number_and_two_of_an_even_one(self):
        """Each row's points in the file, in order; one SyncTeX has no line for, or another file's, is left out."""
        for rows, lines in ((2, [1, 1, 2, 2]), (3, [2, 2]), (4, [2, 2, 3, 3]), (5, [3, 3]), (6, [3, 3, 4, 4])):
            with self.subTest(rows=rows):
                answers: dict[tuple[float, float], tuple[str, int] | None] = {}
                for row in range(rows, 0, -1):
                    answers |= {(x, 7.0 * row): ("main.tex", row) for x in (10.0, 50.0)}
                    answers |= {(90.0, 7.0 * row): ("other.tex", row), (130.0, 7.0 * row): None}
                self.assertEqual(sorted(pick_source.middle_lines(answers, "main.tex")), lines)
        self.assertEqual(pick_source.middle_lines({}, "main.tex"), [])


class PlacedElsewhere(Base):
    """A drag over a table of results.tex, SyncTeX naming main.tex's \\end{document} for all or part of it."""

    BOX = (10.0, 20.0, 150.0, 60.0)

    def setUp(self):
        """The split manuscript, and what the stubs answer: boxes gives the lines that print, by file and line."""
        super().setUp()
        self.D = ps.APP.docs[0]
        self.main.write_text(MAIN, encoding="utf-8")
        (self.src / "intro.tex").write_text(INTRO, encoding="utf-8")
        (self.src / "results.tex").write_text(RESULTS % "XXX", encoding="utf-8")
        self.boxes = {("results.tex", line): (1, 10.0, 20.0, 140.0, 10.0 * k) for k, line in enumerate((8, 9, 10), 2)}
        self.asked: list[tuple[float, float]] = []

    def picked(self, text, edit, words=(), box=BOX, context=None):
        """pick for box, SyncTeX naming edit(x, y) - a file and a line - at each point, the page printing text there and
        words beside it; context is the run's own when None."""

        def point(_pdf, _page, x, y):
            """Record the point asked, and answer it."""
            self.asked.append((x, y))
            name, line = edit(x, y)
            return str(self.D.build / name), line

        def view(_pdf, tex, line, *, page_hint=None):
            """The box the test gave the line."""
            row = self.boxes.get((tex.rsplit("/", 1)[-1], line))
            return [] if row is None else [row]

        request = location_input.PickRequest(self.D.dir / "pages", 1, box, (600.0, 800.0), None, ((600.0, 800.0),))
        with (
            mock.patch.object(pick_source, "synctex_edit", point),
            mock.patch.object(pick_source, "synctex_view", view),
            mock.patch.object(pick_source, "region_text", return_value=text),
            mock.patch.object(pick_source.PageWordsCache, "read", return_value=tuple(words)),
        ):
            return pick_resolve.pick(self.D, request, context or ps.APP.location_service.context())

    def place(self, got):
        """The file name and default lines of an answer."""
        assert isinstance(got, pick_resolve.Picked), got
        return got.file.name, got.traced.lo, got.traced.hi

    def test_a_row_some_of_whose_points_are_in_another_file_is_picked_there(self):
        """The X column's points name main.tex:6 and the others results.tex's \\end{tabularx}: a row of numbers, which
        the file SyncTeX names most for does not hold and gives no warning for, is answered with the table."""
        got = self.picked("2020 63.85 19.48", lambda x, _y: ("main.tex", 6) if x < 110 else ("results.tex", 10))
        self.assertEqual(self.place(got), ("results.tex", 4, 11))

    def test_an_answer_in_another_file_names_the_version_of_that_file(self):
        """src_mtime is the mtime of the file the answer is in, and the lines the run keeps under it are that file's:
        for a table found by the points of its own file, and for a name kept in a macro file SyncTeX names nothing of."""
        versions = {"main.tex": 1_000_000.5, "results.tex": 2_000_000.5, "macros.tex": 3_000_000.5}
        named = "\\documentclass{article}\n\\input{macros}\n\\begin{document}\n\n\\plantname\n\n\\input{results}\n\\end{document}\n"
        (self.src / "macros.tex").write_text(MacroFile.MACROS, encoding="utf-8")
        for main, text, edit, name in (
            (MAIN, self.ROW, self.split_points, "results.tex"),
            (named, "Heron Marsh Plant", lambda _x, _y: ("main.tex", 5), "macros.tex"),
        ):
            with self.subTest(name=name):
                self.main.write_text(main, encoding="utf-8")
                for file, mtime in versions.items():
                    os.utime(self.src / file, (mtime, mtime))
                context = ps.APP.location_service.context()
                got = self.picked(text, edit, context=context)
                self.assertEqual((self.place(got)[0], got.src_mtime), (name, versions[name]))
                kept = context.counted.get(str(self.src / name), versions[name])
                self.assertEqual(list(kept or ()), (self.src / name).read_text(encoding="utf-8").splitlines())

    def test_a_table_none_of_whose_points_are_in_its_file_is_found_by_the_words_beside_it(self):
        """With X columns alone every point of the table names main.tex:6. The caption above it is in results.tex."""
        caption = pick_source.PageWord(20.0, 5.0, 60.0, 15.0, "Seasonal")
        got = self.picked(
            "System Heat Power Boiler 41.27 12.63 2020 63.85 19.48",
            lambda _x, y: ("main.tex", 6) if y > 18 else ("results.tex", 5),
            [caption],
        )
        self.assertEqual(self.place(got), ("results.tex", 4, 11))

    def test_a_file_that_repeats_the_words_and_prints_elsewhere_is_not_picked(self):
        """The same drag where results.tex's lines print at the foot of the page: the words alone move no pin."""
        self.boxes = {key: (1, 10.0, 700.0, 140.0, 30.0) for key in self.boxes}
        got = self.picked("2020 63.85 19.48", lambda x, _y: ("main.tex", 6) if x < 110 else ("results.tex", 10))
        self.assertEqual(self.place(got)[0], "main.tex")

    def test_an_answer_that_holds_the_drag_asks_nothing_more(self):
        """A sentence SyncTeX names right is answered from the box's own points, though another file is beside it; so is
        a point (GET /api/pair-place), and a manuscript in one file asks for no other whatever its answer holds."""
        beside = [pick_source.PageWord(20.0, 5.0, 60.0, 15.0, "Seasonal")]
        got = self.picked("The storage tank supplies heat", lambda _x, _y: ("intro.tex", 2), beside)
        self.assertEqual(self.place(got), ("intro.tex", 2, 2))
        self.picked("63.85", lambda _x, _y: ("main.tex", 6), beside, (10.0, 20.0, 10.0, 20.0))
        self.main.write_text(INTRO, encoding="utf-8")
        self.picked("2020 63.85 19.48", lambda _x, _y: ("main.tex", 2), beside)
        self.assertTrue(all(y >= 20.0 for _x, y in self.asked), self.asked)

    ROW = "2020 63.85 19.48"  # a row of results.tex, whose \end{tabularx} is line 10

    def split_points(self, x, _y):
        """The box's points left of x = 110 in main.tex's \\end{document}, the others in results.tex's table."""
        return ("main.tex", 6) if x < 110 else ("results.tex", 10)

    def column(self, *tops):
        """A word over the box's columns at each height."""
        return [pick_source.PageWord(20.0, top, 60.0, top + 8.0, "w%d" % top) for top in tops]

    def test_an_inner_row_of_a_table_none_of_whose_points_are_in_its_file_is_found_further_out(self):
        """Every cell of a table of X columns names main.tex:6, those beside an inner row too. The words above are asked
        further and further out, up to the caption, which is in results.tex; not every cell on the way is. So are they
        where the one word in the box does not tell that main.tex:6, which the page's corner names as well, printed it."""
        box = (10.0, 220.0, 150.0, 230.0)
        self.boxes = {("results.tex", 10): (1, 10.0, 170.0, 140.0, 100.0)}
        cells = self.column(*range(40, 220, 10), *range(232, 420, 10))
        for held in ((), self.column(221)):
            with self.subTest(held=len(held)):
                self.asked.clear()
                got = self.picked(
                    self.ROW,
                    lambda _x, y: ("results.tex", 5) if 0 < y < 35 else ("main.tex", 6),
                    [*self.column(20), *held, *cells],
                    box,
                )
                self.assertEqual(self.place(got), ("results.tex", 4, 11))
                beside = [y for _x, y in self.asked if y and not box[1] <= y <= box[3]]
                self.assertLessEqual(len(beside), 14, beside)

    def test_the_words_beside_a_box_are_asked_no_further_than_a_line_of_their_own(self):
        """A citation's number, which no line of the file writes: the words beside it are other lines of the same file,
        so two on a side are asked, and the answer stands without a warning."""
        words = self.column(*range(20, 200, 10), *range(262, 500, 10))
        got = self.picked("[12]", lambda _x, y: ("intro.tex", 2 if 200 < y < 260 else 1), words, (10, 210, 150, 250))
        self.assertEqual(self.place(got), ("intro.tex", 2, 2))
        self.assertFalse(got.traced.weak)
        self.assertEqual(len([y for _x, y in self.asked if not 210 <= y <= 250]), 4)

    def test_a_row_no_file_is_found_for_is_a_weak_match(self):
        """Nothing beside the row names its file. The line that ends the document, or one that reads a file, prints no
        row, and the row's numbers have no weight that would say so: the answer carries the weak match's warning."""
        for line in (6, 4):
            with self.subTest(line=line):
                got = self.picked(self.ROW, lambda _x, _y, line=line: ("main.tex", line), self.column(5, 70))
                self.assertEqual(self.place(got)[0], "main.tex")
                self.assertEqual((got.traced.score, got.traced.weak), (0.0, True))
                self.assertIn("0%", location_http.pick_answer(got)["warn"])

    def test_a_row_the_paragraph_around_the_line_holds_a_number_of_is_not_said_to_be_held_by_none(self):
        """The year of the row is in the sentence below \\input{intro}: 0% would be untrue of the answer."""
        self.main.write_text(MAIN.replace("\\input{results}", "In 2020 it rained."), encoding="utf-8")
        got = self.picked(self.ROW, lambda _x, _y: ("main.tex", 4), self.column(5, 70))
        self.assertEqual((self.place(got), got.traced.score), (("main.tex", 4, 5), None))

    def test_a_row_of_the_names_of_the_files_the_line_reads_is_not_on_that_line(self):
        """main.tex:5 is \\input{results}, and the row prints "results"."""
        text = (RESULTS % "XXX").replace("Boiler & 41.27 & 12.63", "method & results & intro")
        (self.src / "results.tex").write_text(text, encoding="utf-8")
        got = self.picked("method results intro", lambda x, _y: ("main.tex", 5) if x < 110 else ("results.tex", 10))
        self.assertEqual(self.place(got), ("results.tex", 4, 11))

    def test_an_answer_that_holds_the_words_but_prints_elsewhere_is_looked_for_in_the_other_file(self):
        """A sentence of main.tex repeats the row's numbers and prints at the foot of the page."""
        self.main.write_text(MAIN.replace("\\input{intro}", "In 2020 it was 63.85 and 19.48."), encoding="utf-8")
        self.boxes["main.tex", 4] = (1, 10.0, 700.0, 140.0, 10.0)
        self.assertEqual(self.place(self.picked(self.ROW, self.split_points)), ("results.tex", 4, 11))

    def test_a_file_the_boxs_own_points_are_in_needs_no_boxes(self):
        """A table whose lines print all over the document gets no mark. SyncTeX named its file for the drag's points,
        so the words decide. A file only a word beside the drag is in is none SyncTeX named for it."""
        self.boxes = {}
        self.assertEqual(self.place(self.picked(self.ROW, self.split_points)), ("results.tex", 4, 11))
        got = self.picked(self.ROW, lambda _x, y: ("main.tex", 6) if y > 18 else ("results.tex", 5), self.column(5))
        self.assertEqual(self.place(got)[0], "main.tex")

    def test_a_file_that_holds_less_than_half_of_the_words_is_not_picked(self):
        """The table prints under the box and holds one of the drag's three numbers."""
        self.assertEqual(self.place(self.picked("2020 77.12 88.34", self.split_points))[0], "main.tex")

    def test_a_point_asks_for_no_word_beside_it(self):
        """GET /api/pair-place's point on a number its line does not hold, with words of another file above and below."""
        words = [pick_source.PageWord(5.0, top, 15.0, top + 8.0, "Seasonal") for top in (5.0, 40.0)]
        self.picked(
            "63.85", lambda _x, y: ("results.tex", 5) if y != 20.0 else ("main.tex", 6), words, (10, 20, 10, 20)
        )
        self.assertEqual({y for _x, y in self.asked}, {20.0})

    def test_only_a_file_of_the_manuscript_is_read(self):
        """A file outside the tree and one in the state folder hold the row and print under the box: neither is read,
        so neither is the answer."""
        kept = self.src / "kept"
        kept.mkdir()
        outside = self.src.parent / "outside.tex"
        context = dataclasses.replace(ps.APP.location_service.context(), state=kept)
        for path in (outside, kept / "rows.tex"):
            path.write_text(RESULTS % "XXX", encoding="utf-8")
            self.boxes = {(path.name, line): (1, 10.0, 20.0, 140.0, 10.0 * k) for k, line in enumerate((8, 9, 10), 2)}
            with self.subTest(path=path.name):
                got = self.picked(
                    self.ROW, lambda x, _y, path=path: ("main.tex", 6) if x < 110 else (path, 10), context=context
                )
                self.assertEqual(self.place(got)[0], "main.tex")

    def test_a_bibliography_beside_the_box_is_no_file_to_answer(self):
        """The .bbl of the manuscript holds the drag's words and prints under the box."""
        (self.src / "main.bbl").write_text(RESULTS % "XXX", encoding="utf-8")
        self.boxes = {("main.bbl", line): (1, 10.0, 20.0, 140.0, 10.0 * k) for k, line in enumerate((8, 9, 10), 2)}
        got = self.picked(self.ROW, lambda x, _y: ("main.tex", 6) if x < 110 else ("main.bbl", 10))
        self.assertEqual(self.place(got)[0], "main.tex")

    def test_a_generated_bibliographys_entry_stays_on_its_print_command(self):
        """No line holds an entry's words, so a table beside it that repeats its numbers is no place for it."""
        self.main.write_text(MAIN.replace("\\end{document}", "\\printbibliography\n\\end{document}"), encoding="utf-8")
        got = self.picked(self.ROW, self.split_points)
        self.assertEqual(self.place(got), ("main.tex", 6, 6))

    def test_the_other_files_lines_are_those_the_build_read(self):
        """Lines added to the head of results.tex since the build: SyncTeX's line is carried to where it stands now, as
        the numbers of a drag too common to weigh leave SyncTeX's line to answer."""
        built = {"main.tex": MAIN, "results.tex": RESULTS % "XXX"}
        record = {name: built_source.text_lines(text.encode()) for name, text in built.items()}
        pages = self.D.dir / "pages"
        pages.mkdir(parents=True, exist_ok=True)
        (pages / built_source.SOURCE_NAME).write_text(built_source.encode(record), encoding="utf-8")
        text = "A paragraph added since.\n\n" * 6 + built["results.tex"]
        (self.src / "results.tex").write_text(text, encoding="utf-8")
        got = self.picked("2020", self.split_points)
        self.assertEqual(self.place(got), ("results.tex", 16, 23))


@dataclasses.dataclass(frozen=True)
class BuiltPage:
    """The first page of a real build, with the words it prints: what a drag is asked on."""

    build: str
    words: tuple[pick_source.PageWord, ...]

    def pick(self, first: str, last: str, pad: tuple[float, float], nth: int = 0) -> dict[str, Any]:
        """The answer for a box from the nth word first to the next word last, pad points wider on each side."""
        at = [k for k, word in enumerate(self.words) if word.text == first][nth]
        end = next(k for k in range(at, len(self.words)) if self.words[k].text == last)
        a, z = self.words[at], self.words[end]
        x, y = pad
        box = {"x0": a.left - x, "y0": a.top - y, "x1": z.right + x, "y1": z.bottom + y}
        return pick({"page": 1, **box, "pdf_build": self.build})


def built_page(test: unittest.TestCase, D: Doc) -> BuiltPage:
    """Build D with LaTeX and read its first page."""
    test.assertIsInstance(ps.APP.build_requests.build_all(D, force=True), BuildOk)
    pages = document_store.cur_pages(D)
    context = ps.APP.location_service.context()
    pdf = context.builds.publication(D, pages.name, context.state).pdf
    return BuiltPage(pages.name, pick_source.PageWordsCache().read(pdf, 1, None))


class RealSplitManuscript(Base):
    """The tables of a manuscript split with \\input, built with LaTeX."""

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_a_tabularx_in_an_input_file_is_picked_in_that_file(self):
        """A box around the whole table and around one row of it, for a table with X columns beside others and one of X
        columns alone: results.tex's table, where SyncTeX's most named file is main.tex."""
        needs_tex_files(self, "tabularx.sty", "booktabs.sty")
        self.D = ps.APP.docs[0]
        self.main.write_text(MAIN, encoding="utf-8")
        (self.src / "intro.tex").write_text(INTRO, encoding="utf-8")
        for columns in ("Xrr", "XXX"):
            (self.src / "results.tex").write_text(RESULTS % columns, encoding="utf-8")
            self.assertIsInstance(ps.APP.build_requests.build_all(self.D, force=True), BuildOk)
            pages = document_store.cur_pages(self.D)
            context = ps.APP.location_service.context()
            pdf = context.builds.publication(self.D, pages.name, context.state).pdf
            words = pick_source.PageWordsCache().read(pdf, 1, None)
            found = {name: next(w for w in words if w.text == name) for name in ("System", "2020", "19.48")}
            named = pick_source.by_synctex(
                pdf, 1, found["2020"].left, found["2020"].top, found["2020"].right, found["2020"].bottom
            )
            assert named is not None
            self.assertTrue(named[0].endswith("main.tex"), "this TeX names the table's own file: nothing to test")
            for first in ("System", "2020"):
                with self.subTest(columns=columns, first=first):
                    a, z = found[first], found["19.48"]
                    answer = pick(
                        {
                            "page": 1,
                            "x0": a.left - 3,
                            "y0": a.top - 1.5,
                            "x1": z.right + 3,
                            "y1": z.bottom + 1.5,
                            "pdf_build": pages.name,
                        }
                    )
                    self.assertTrue(answer["file"].endswith("results.tex"), answer)
                    self.assertEqual((answer["lo"], answer["hi"]), (4, 11), answer)
                    self.assertEqual(answer["warn"], "")

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_inner_rows_of_a_table_of_x_columns_alone_are_picked_in_that_file(self):
        """The first two cells of three inner rows of eight: every cell on any side of the box names main.tex, and only
        the caption above the table names results.tex."""
        needs_tex_files(self, "tabularx.sty", "booktabs.sty")
        rows = "".join("%d & %d.27 & %d.63 \\\\\n" % (2020 + k, 41 + k, 12 + k) for k in range(8))
        text = (RESULTS % "XXX").replace("2020 & 63.85 & 19.48 \\\\\n", rows)
        self.main.write_text(MAIN, encoding="utf-8")
        (self.src / "intro.tex").write_text(INTRO, encoding="utf-8")
        (self.src / "results.tex").write_text(text, encoding="utf-8")
        on_page = built_page(self, ps.APP.docs[0])
        answer = on_page.pick("2023", "46.27", (3.0, 1.5))
        self.assertTrue(answer["file"].endswith("results.tex"), answer)
        self.assertEqual((answer["lo"], answer["hi"], answer["warn"]), (4, 18, ""), answer)


class RealMacros(Base):
    """A name kept in a macro, built with LaTeX: where TeX prints it decides which line SyncTeX names."""

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_a_name_is_picked_at_its_definition_unless_a_sentence_prints_it(self):
        """The name on a line of its own and in a heading, boxed closely and loosely, and in the page's header, whose
        line in SyncTeX is one of the sentences that call the same macro: the definition. So is the name on a line of
        its own between two such sentences, which a loose box reaches. In a sentence: the sentence."""
        filler = (
            "The storage tank supplies heat while the pump rests, and each valve opens before the next one closes. "
        )
        visits = "".join("At \\plantname{} we saw this %d. %s\n\n" % (k, filler * 4) for k in range(1, 25))
        self.main.write_text(
            "\\documentclass{article}\n\\newcommand{\\plantname}{Heron Marsh Pilot Plant}\n"
            "\\pagestyle{myheadings}\\markright{\\plantname}\n\\begin{document}\n"
            "Copper pipes carry the brine to the well.\n\n\\plantname\n\nAnother remark ends this part.\n\n"
            "\\section{\\plantname}\nThe well is deep and the water is cold.\n\n"
            "The gate of \\plantname{} opens at noon.\n\n\\plantname\n\nThe gate of \\plantname{} closes at dusk.\n\n"
            + visits
            + "\\end{document}\n",
            encoding="utf-8",
        )
        on_page = built_page(self, ps.APP.docs[0])
        self.assertEqual([w.text for w in on_page.words[:4]], ["Heron", "Marsh", "Pilot", "Plant"], "no header first")
        for nth, name in ((0, "the header"), (1, "alone"), (2, "a heading"), (4, "alone between two that call it")):
            for pad in ((1.0, 0.5), (3.0, 2.0), (4.0, 3.0)):
                with self.subTest(name=name, pad=pad):
                    answer = on_page.pick("Heron", "Plant", pad, nth)
                    self.assertTrue(answer["raw_lo"] <= 2 <= answer["raw_hi"], answer)
                    self.assertEqual((answer["score"], answer["warn"]), (1.0, ""), answer)
        for nth, line in ((3, 14), (5, 18)):
            for pad in ((1.0, 0.5), (3.0, 2.0), (4.0, 3.0)):
                with self.subTest(line=line, pad=pad):
                    answer = on_page.pick("Heron", "Plant", pad, nth)
                    self.assertEqual((answer["lo"], answer["hi"], answer["warn"]), (line, line, ""), answer)
        answer = on_page.pick("Heron", "saw", (1.0, 0.5), 6)
        self.assertEqual((answer["lo"], answer["hi"], answer["warn"]), (20, 20, ""), answer)

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_an_entry_of_the_contents_is_picked_at_its_heading_where_the_manuscript_holds_a_contents_file(self):
        """Who compiles the manuscript in its own folder too leaves main.toc there, which every build writes anew: it is
        no text of the manuscript, and the answer is the one of a folder without it."""
        self.main.write_text(
            "\\documentclass{article}\n\\begin{document}\n\\tableofcontents\n\\section{Copper pipes}\nThe brine.\n"
            "\\section{Heron marsh}\nThe well is deep.\n\\end{document}\n",
            encoding="utf-8",
        )
        entries = (("Copper", "Copper pipes", 4), ("Heron", "Heron marsh", 6))
        (self.src / "main.toc").write_text(
            "".join(
                "\\contentsline {section}{\\numberline {%d}%s}{1}{}%%\n" % (at, title)
                for at, (_, title, _) in enumerate(entries, 1)
            ),
            encoding="utf-8",
        )
        on_page = built_page(self, ps.APP.docs[0])
        for word, title, line in entries:
            with self.subTest(entry=title):
                answer = on_page.pick(word, title.split()[1], (1.0, 0.5))
                self.assertEqual((answer["name"], answer["lo"], answer["hi"]), ("main.tex", line, line), answer)
