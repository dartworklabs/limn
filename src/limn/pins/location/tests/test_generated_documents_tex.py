"""The smallest documents that the search for the line of a printed word answers wrongly, too widely or not at all.

Random documents were built with a mark behind every word, so that TeX itself told which line printed it, and the search
was asked about each word. Every document here is what was left of a failure when nothing more could be taken away, or
the same failure in words a person would write. The lines a test expects were read off the document by hand.

Each failing test is a strict xfail that accepts only a wrong answer (AssertionError): a document that no longer prints
its words raises LookupError and fails the suite, and so does a test that begins to pass.

Run: uv run pytest -q src/limn/pins/location/tests/test_generated_documents_tex.py
"""

import subprocess
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

import pytest

from limn.pins.location import source
from limn.platform.traced_pages import TracedPages

from helpers import needs_tex, needs_tex_files

Answer = tuple[str, tuple[int, ...]]  # a printed word, and the lines of main.tex it is said to come from


def answers(text: str, *, runs: int = 1) -> list[Answer]:
    """Build text as main.tex with pdfLaTeX, `runs` times, and ask where every word of its first page came from. A word
    without an answer has no lines."""
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        (home / "main.tex").write_text(text, encoding="utf-8")
        for _ in range(runs):
            subprocess.run(
                ["pdflatex", "-no-shell-escape", "-synctex=1", "-interaction=nonstopmode", "main.tex"],
                cwd=home,
                check=True,
                capture_output=True,
                timeout=120,
            )
        lines = text.split("\n")

        def read(name: str) -> Sequence[str] | None:
            """The lines of main.tex, None for a file that is not the manuscript's."""
            return lines if Path(name).name == "main.tex" else None

        pdf = home / "main.pdf"
        words = source.level_words(source.PageWordsCache().read(pdf, 1, None), None)
        page = TracedPages().read(pdf, 1, lambda: words, read)
        if page is None:
            raise LookupError("the build kept no record of its page")
        return [
            (word.text, () if came is None else tuple(line for _, line in came.at))
            for word, came in zip(words, page.came, strict=True)
        ]


class GeneratedDocumentsTex(unittest.TestCase):
    """Words of small documents, each held to the lines that wrote it."""

    def assert_from(self, page: Sequence[Answer], phrase: str, lines: set[int], *, nth: int = 1) -> None:
        """Hold every word of the nth place where page prints phrase to an answer that names `lines` and no other."""
        wanted = phrase.split()
        texts = [text for text, _ in page]
        starts = [at for at in range(len(texts)) if texts[at : at + len(wanted)] == wanted]
        if len(starts) < nth:
            raise LookupError(f"{phrase!r} is printed {len(starts)} times in {' '.join(texts)!r}")
        said = page[starts[nth - 1] : starts[nth - 1] + len(wanted)]
        wrong = [(text, found) for text, found in said if not found or not set(found) <= lines]
        self.assertEqual(wrong, [], f"written on {sorted(lines)}")

    @needs_tex("pdflatex", "pdftotext")
    def test_a_paragraph_is_told_line_by_line(self) -> None:
        """What the tests below ask, of a document that has nothing to trip over: the helper reads the answers right."""
        page = answers(r"""\documentclass{article}
\begin{document}
The wall is cold
and the air is warm.
\end{document}
""")
        self.assert_from(page, "The wall is cold", {3})
        self.assert_from(page, "and the air is warm.", {4})

    @pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="words of a moved box are laid in the page's order, column by column"
    )
    @needs_tex("pdflatex", "pdftotext")
    def test_a_cell_of_a_resized_table_is_of_its_own_row(self) -> None:
        """A number of the first row is not answered, as sure, with the last row that holds the same number."""
        page = answers(r"""\documentclass{article}
\usepackage{graphicx}
\begin{document}
\resizebox{0.5\linewidth}{!}{%
\begin{tabular}{lr}
Heat pump & 39 \\
Wall & 4 \\
Heat tank & 39
\end{tabular}}
\end{document}
""")
        self.assert_from(page, "39", {6})

    @pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason="a run-in heading is looked for only from the line its text begins at",
    )
    @needs_tex("pdflatex", "pdftotext")
    def test_a_run_in_heading_is_not_the_text_that_repeats_it(self) -> None:
        """The words of a \\paragraph heading are of its line, not of the sentence after it that begins with them."""
        page = answers(r"""\documentclass{article}
\begin{document}
\paragraph{Heat flow}
Heat flow is the energy that crosses a wall.
\end{document}
""")
        self.assert_from(page, "Heat flow", {3})

    @pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="the first word after a label is seated before the label in its row"
    )
    @needs_tex("pdflatex", "pdftotext")
    def test_the_first_word_after_an_item_label_is_not_the_label(self) -> None:
        """An item whose text begins on the line under its label, with the label's word."""
        page = answers(r"""\documentclass{article}
\begin{document}
\begin{description}
\item[Heat]
Heat is energy.
\end{description}
\end{document}
""")
        self.assert_from(page, "Heat", {5}, nth=2)

    @pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="the first word after a label is seated before the label in its row"
    )
    @needs_tex("pdflatex", "pdftotext")
    def test_the_first_word_of_an_amsart_abstract_is_of_its_line(self) -> None:
        """The class prints "Abstract." in the row of the first word, which is not of the line of \\begin{abstract}."""
        needs_tex_files(self, "amsart.cls")
        page = answers(r"""\documentclass{amsart}
\begin{document}
\title{Walls}
\begin{abstract}
Heat flows in the wall.
\end{abstract}
\maketitle
\end{document}
""")
        self.assert_from(page, "Heat", {5})

    @pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason="a command between two words costs their line the bonus of a neighbour",
    )
    @needs_tex("pdflatex", "pdftotext")
    def test_a_footnote_is_not_the_body_text_that_repeats_it(self) -> None:
        """A note with a word in a macro of the author's, and the same words without it in the text after the note."""
        page = answers(r"""\documentclass{article}
\newcommand{\rev}[1]{\emph{#1}}
\begin{document}
We solve the model.\footnote{The heat flow of the \rev{outer} wall
is small.} The heat flow of the outer wall is small here.
\end{document}
""")
        self.assert_from(page, "The heat flow of the outer wall", {5}, nth=1)
        self.assert_from(page, "The heat flow of the outer wall", {4}, nth=2)

    @pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="the text of \\newenvironment is not read, and is found elsewhere"
    )
    @needs_tex("pdflatex", "pdftotext")
    def test_what_an_environment_begins_with_is_not_the_same_words_elsewhere(self) -> None:
        """A title that \\newenvironment prints is of its definition or its \\begin, not of a sentence far above."""
        page = answers(r"""\documentclass{article}
\newenvironment{keyresult}{\par\textbf{Main result of this paper.}\quad}{\par}
\begin{document}
We give the main result of this paper in a box.

\begin{keyresult}
Heat flows.
\end{keyresult}
\end{document}
""")
        self.assert_from(page, "Main result of this paper.", {2, 6})

    @pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="the text of \\newenvironment is not read, and its \\end prints none"
    )
    @needs_tex("pdflatex", "pdftotext")
    def test_what_an_environment_ends_with_is_not_its_last_line(self) -> None:
        """Words that the end of an environment prints are of its definition or its \\end, not of the line before."""
        page = answers(r"""\documentclass{article}
\newenvironment{remark}{\par\noindent\textbf{Remark.}\ }{\ End of remark.\par}
\begin{document}
\begin{remark}
The wall is warm.
\end{remark}
\end{document}
""")
        self.assert_from(page, "End of remark.", {2, 6})

    @pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="an argument list with braces in it hides a \\NewDocumentCommand"
    )
    @needs_tex("pdflatex", "pdftotext")
    def test_the_text_of_a_command_with_a_default_is_not_the_same_words_elsewhere(self) -> None:
        """A command whose arguments are {O{} m} is read like one whose arguments are {o m}."""
        page = answers(r"""\documentclass{article}
\NewDocumentCommand{\flow}{O{} m}{heat flow of the wall #2}
\begin{document}
The heat flow of the wall is small.

Here \flow{now} is it.
\end{document}
""")
        self.assert_from(page, "heat flow of the wall", {2, 6}, nth=2)

    @pytest.mark.xfail(strict=True, raises=AssertionError, reason="a macro that \\csname names is not read")
    @needs_tex("pdflatex", "pdftotext")
    def test_the_text_of_a_csname_macro_is_not_the_same_words_elsewhere(self) -> None:
        """A macro defined through \\csname is of its definition or its call."""
        page = answers(r"""\documentclass{article}
\expandafter\def\csname flow\endcsname{heat flow of the wall}
\begin{document}
The heat flow of the wall is small.

Here \flow{} is it.
\end{document}
""")
        self.assert_from(page, "heat flow of the wall", {2, 6}, nth=2)

    @pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason="words that TeX reads again are laid after those it read the first time",
    )
    @needs_tex("pdflatex", "pdftotext")
    def test_the_rounds_of_a_loop_are_of_its_body(self) -> None:
        """What a \\loop prints is of the line in it that holds the words, not of the line of \\repeat."""
        page = answers(r"""\documentclass{article}
\newcount\n
\begin{document}
Heat flow of the wall.
\n=0
\loop
  heat flow
  \advance\n by 1
\ifnum\n<3
\repeat
of the wall.
\end{document}
""")
        self.assert_from(page, "heat flow heat flow heat flow", {7})

    @pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason="words are laid in the source's order, and swapped arguments are not in it",
    )
    @needs_tex("pdflatex", "pdftotext")
    def test_an_argument_printed_after_a_later_one_is_of_its_line(self) -> None:
        """The first argument of a macro that prints its second one first, over two lines."""
        page = answers(r"""\documentclass{article}
\newcommand{\swap}[2]{#2 #1}
\begin{document}
\swap{of heat}{the flow of
the pump} is small.
\end{document}
""")
        self.assert_from(page, "of heat", {4})

    @pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason="a word cut in the source is asked for only when no whole one is near",
    )
    @needs_tex("pdflatex", "pdftotext")
    def test_a_word_cut_by_a_comment_sign_is_not_the_same_word_before_it(self) -> None:
        """A word that a % at the end of a line joins, after the same word whole."""
        page = answers(r"""\documentclass{article}
\begin{document}
the field heat field
fie%
ld result of the wall.
\end{document}
""")
        self.assert_from(page, "field", {4, 5}, nth=3)

    @pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="the .ent file of the notes is not one read right back"
    )
    @needs_tex("pdflatex", "pdftotext")
    def test_the_text_of_an_endnote_has_an_answer(self) -> None:
        """The endnotes package prints the notes from a file it wrote: they are of the line of \\endnote."""
        needs_tex_files(self, "endnotes.sty")
        page = answers(r"""\documentclass{article}
\usepackage{endnotes}
\begin{document}
The wall is cold.\endnote{A model of energy in winter.} It loses heat.

\theendnotes
\end{document}
""")
        self.assert_from(page, "model of energy in winter.", {4})

    @pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason="a text laid on its own has to weigh more than a short name or a date",
    )
    @needs_tex("pdflatex", "pdftotext")
    def test_a_short_author_and_a_date_on_a_title_page_have_an_answer(self) -> None:
        """A report prints its title on a page of its own, where each part of it is looked for alone."""
        page = answers(r"""\documentclass{report}
\title{Heat in walls}
\author{Ann Lee}
\date{May 2026}
\begin{document}
\maketitle
\end{document}
""")
        self.assert_from(page, "Heat in walls", {2})
        self.assert_from(page, "Ann Lee", {3})
        self.assert_from(page, "May 2026", {4})

    @pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason="a head is answered only when its words stand in one place of the text",
    )
    @needs_tex("pdflatex", "pdftotext")
    def test_a_running_head_has_an_answer_when_the_text_repeats_the_heading(self) -> None:
        """A running head is of its heading, also where a sentence says the same words."""
        page = answers(
            r"""\documentclass{article}
\pagestyle{headings}
\begin{document}
\section{Heat balance}
The heat balance of a wall is simple.
\end{document}
""",
            runs=2,
        )
        self.assert_from(page, "HEAT BALANCE", {4})

    @pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason="text that ends where its page does is taken for a head, and found twice",
    )
    @needs_tex("pdflatex", "pdftotext")
    def test_a_page_that_ends_on_its_only_line_has_an_answer_when_it_repeats_itself(self) -> None:
        """A paragraph of three rows on one source line that ends with \\clearpage: every row is of that line."""
        sentence = "A cold wall loses more heat than a warm one does in the same room under the same sky at night."
        page = answers(rf"""\documentclass{{article}}
\begin{{document}}
{sentence} {sentence}\clearpage
\end{{document}}
""")
        self.assert_from(page, sentence, {3})

    @pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason="nothing bounds what a float may print from above, so all before it may",
    )
    @needs_tex("pdflatex", "pdftotext")
    def test_a_caption_is_not_also_the_heading_that_says_the_same(self) -> None:
        """The words after "Figure 1:" are of the \\caption alone."""
        page = answers(r"""\documentclass{article}
\begin{document}
\section{Heat model}
The heat model of the wall is simple.
\begin{figure}[h]
\caption{Heat model}
\end{figure}
\end{document}
""")
        self.assert_from(page, "Heat model", {6}, nth=2)

    @pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="a number that stands alone in its row is taken for one TeX counted"
    )
    @needs_tex("pdflatex", "pdftotext")
    def test_a_number_alone_in_a_row_of_a_long_table_is_of_that_row(self) -> None:
        """A row of a longtable with an empty first cell: its number is not of every row of the table."""
        needs_tex_files(self, "longtable.sty")
        page = answers(
            r"""\documentclass{article}
\usepackage{longtable}
\begin{document}
\begin{longtable}{lr}
heat & 39 \\
wall & 2 \\
 & 39 \\
\end{longtable}
\end{document}
""",
            runs=2,
        )
        self.assert_from(page, "39", {7}, nth=2)


if __name__ == "__main__":
    unittest.main()
