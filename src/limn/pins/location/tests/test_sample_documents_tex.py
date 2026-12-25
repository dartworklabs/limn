"""Printed words whose source line the search misses, one small document for each cause found in TeX Live's own samples.

Every paper, template and manual of the documentation tree that builds was asked word by word, against a truth taken from
marks set in the source. Each cause of a wrong, missing or needlessly wide answer is shrunk here to a few lines and one
engine. The tests are strict: the change that mends a cause has to take its mark off. The documents need nothing beyond
TeX Live's base and recommended LaTeX collections. A build that fails, or a word that is not printed, is an error and not
the expected failure, so that no test keeps its mark for another reason than the one it names.

Run: uv run pytest -q src/limn/pins/location/tests/test_sample_documents_tex.py
"""

import subprocess
import tempfile
import unittest
from functools import partial
from pathlib import Path

import pytest

from limn.builds import built_source
from limn.pins.location import source
from limn.pins.location.box_lines_rules import OnLines, PrintedWord, box_lines, is_number, sides
from limn.platform.traced_pages import TracedPage, TracedPages

from helpers import needs_tex

TOOLS = ("pdflatex", "synctex", "pdftotext")


def article(body: str, preamble: str = "", document_class: str = "article") -> str:
    """A document of `document_class` with `body`; `preamble` is whole lines, or nothing."""
    return "\\documentclass{%s}\n%s\\begin{document}\n%s\n\\end{document}\n" % (document_class, preamble, body)


def line_of(text: str, part: str) -> int:
    """The number of the one line of `text` that holds `part`: where a word asked for was written."""
    (number,) = [n for n, line in enumerate(text.split("\n"), 1) if part in line]
    return number


def pages_of(text: str | bytes) -> list[TracedPage]:
    """The pages of the document `text` as pdfLaTeX prints it, each with where the search says its words came from."""
    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder).resolve()
        (home / "main.tex").write_bytes(text if isinstance(text, bytes) else text.encode())
        options = ["-no-shell-escape", "-synctex=1", "-interaction=nonstopmode", "-halt-on-error"]
        for _ in range(2):  # the second run prints what the first wrote to the .aux file
            command = ["pdflatex", *options, "main.tex"]
            subprocess.run(command, cwd=home, check=True, capture_output=True, timeout=120)
        pdf, words, pages = home / "main.pdf", source.PageWordsCache(), TracedPages()

        def read(name: str) -> list[str] | None:
            """The lines of an input as the server reads them; None for a file that is not the manuscript's."""
            return built_source.lines_below(home, "main.tex") if (home / name).resolve() == home / "main.tex" else None

        found: list[TracedPage] = []
        while True:
            number = len(found) + 1
            page = pages.read(pdf, number, partial(words.read, pdf, number, None), read)
            if page is None:
                return found
            found.append(page)


def lines_said(text: str | bytes, word: str, nth: int = 0) -> tuple[int, ...]:
    """The lines of main.tex that the search names for the `nth` printing of `word` in the document `text` (pages_of);
    empty when it names none."""
    found = [
        tuple(line for tag, line in (came.at if came else ()) if Path(page.names[tag]).name == "main.tex")
        for page in pages_of(text)
        for printed, came in zip(page.words, page.came, strict=True)
        if printed.text == word
    ]
    return found[nth]


class SampleDocumentsTex(unittest.TestCase):
    """The line that wrote a printed word is among the lines the search names for it, and no line the text rules out."""

    def holds(self, text: str, word: str, written: str, nth: int = 0) -> None:
        """Hold the search to naming the line of `text` with `written` for the `nth` printing of `word`."""
        self.assertIn(line_of(text, written), lines_said(text, word, nth))

    @needs_tex(*TOOLS)
    def test_a_word_of_plain_text_is_from_its_line_alone(self):
        """What every other test here builds on: the search reads these builds, and tells one line where nothing is odd."""
        text = article("The first text\ngoes on here.\n\nAnother one follows.")
        self.assertEqual((line_of(text, "goes on"),), lines_said(text, "goes"))

    @pytest.mark.xfail(strict=True, raises=AssertionError, reason="a run-in heading is looked for in the text after it")
    @needs_tex(*TOOLS)
    def test_a_run_in_heading_is_from_the_line_of_its_command(self):
        """TeX sets a \\paragraph heading as the text after it starts, so all its nodes name the text's line; the heading
        is still what \\paragraph{...} says, though the text repeats its words."""
        text = article("\\paragraph{The model}\\label{p}\n% note\nThe model goes on,\nand on in the text.")
        self.holds(text, "model", "\\paragraph{The model}")

    @pytest.mark.xfail(strict=True, raises=AssertionError, reason="a redefined \\url quotes from the brace behind it")
    @needs_tex(*TOOLS)
    def test_a_pasted_bibliography_that_provides_url_is_read(self):
        """IEEEtran's .bbl starts so, and papers that must be one file hold it pasted in."""
        text = article(
            "\\begin{thebibliography}{1}\n\\providecommand{\\url}[1]{#1}\n"
            "\\bibitem{a} Leslie Lamport,\n\\emph{A system}.\n"
            "\\bibitem{b} Donald Knuth,\n\\emph{The book}.\n\\end{thebibliography}"
        )
        self.holds(text, "system.", "A system")

    @pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="a quoted \\end{document} ends the reading of the file"
    )
    @needs_tex(*TOOLS)
    def test_text_after_a_quoted_end_of_the_document_is_found(self):
        """\\verb|\\end{document}| prints the command and does not end the manuscript."""
        text = article("Close it with \\verb|\\end{document}| always.\n\nThe data there.\n\nThe last one.")
        self.holds(text, "there.", "The data there.")

    @pytest.mark.xfail(strict=True, raises=AssertionError, reason="a quoted % cuts its line")
    @needs_tex(*TOOLS)
    def test_text_after_a_quoted_percent_sign_is_found(self):
        """\\verb|%| prints the sign, and the line goes on behind it."""
        text = article(
            "The comments of text.\nA sign \\verb|%| starts comments\nin text. More text below\nstarts comments."
        )
        self.holds(text, "starts", "|%| starts")

    @pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="a word after a label's box is placed before the label"
    )
    @needs_tex(*TOOLS)
    def test_the_first_word_of_a_bibliography_entry_is_from_the_line_under_bibitem(self):
        """Most .tex bibliographies write \\bibitem{key} on a line of its own and the entry below it."""
        text = article(
            "\\begin{thebibliography}{9}\n\\bibitem{a}\nLeslie Lamport,\n\\emph{A system}.\n\\end{thebibliography}"
        )
        self.holds(text, "Leslie", "Leslie Lamport")

    @pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="a word after a label's box is placed before the label"
    )
    @needs_tex(*TOOLS)
    def test_a_first_word_that_the_label_also_has_is_from_its_own_line(self):
        """The same with a label that holds the word: the label's line is then said without a doubt."""
        text = article("\\begin{description}\n\\item[The data]\nThe words\nof the data.\n\\end{description}")
        self.holds(text, "The", "The words", nth=1)

    @pytest.mark.xfail(strict=True, raises=AssertionError, reason="an own verbatim environment is read as code")
    @needs_tex(*TOOLS)
    def test_lines_of_an_own_verbatim_environment_are_found(self):
        """An environment made with fancyvrb's \\DefineVerbatimEnvironment prints its lines as they stand."""
        text = article(
            "Some text.\n\\begin{code}\n\\newcommand{\\data}{The words} % first\n\\begin{table} % second\n\\end{code}\nMore text.",
            "\\usepackage{fancyvrb}\n\\DefineVerbatimEnvironment{code}{Verbatim}{}\n",
        )
        self.holds(text, "second", "% second")

    @pytest.mark.xfail(strict=True, raises=AssertionError, reason="a file that is not UTF-8 has no lines")
    @needs_tex(*TOOLS)
    def test_words_of_a_latin_1_manuscript_are_found(self):
        """LaTeX reads such a file with inputenc, and most papers from before 2018 are written so."""
        text = article("The first text.\n\nThe caf\u00e9 is open.", "\\usepackage[latin1]{inputenc}\n")
        self.assertIn(line_of(text, "is open"), lines_said(text.encode("latin-1"), "open."))

    @pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="text written to a file and read back is not followed"
    )
    @needs_tex(*TOOLS)
    def test_text_written_out_and_read_back_is_from_where_it_was_written(self):
        """Packages that show an example beside its code write it to a file of their own choice and \\input that."""
        text = article(
            "Some text.\n\n\\begin{VerbatimOut}{example.tmp}\nThe data of it.\n\\end{VerbatimOut}\n\\input{example.tmp}",
            "\\usepackage{fancyvrb}\n",
        )
        self.holds(text, "data", "The data of it.")

    @pytest.mark.xfail(strict=True, raises=AssertionError, reason="a redefined \\section is taken for LaTeX's own")
    @needs_tex(*TOOLS)
    def test_text_that_an_own_section_command_adds_is_from_its_definition(self):
        """A manuscript that redefines a command LaTeX has may print text of its own with it."""
        text = article(
            "\\section{First}\nThe text goes on.",
            "\\let\\oldsection\\section\n\\def\\section#1{%\n  Here follows this part:\n  \\oldsection{#1}}\n",
        )
        self.holds(text, "follows", "Here follows")

    @pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="a section named beside a slide is looked for on the slide"
    )
    @needs_tex(*TOOLS)
    def test_a_section_named_in_a_slides_sidebar_is_from_its_section_command(self):
        """beamer lists the sections beside every slide, those still to come among them."""
        text = article(
            "\\section{Opening}\n\\begin{frame}{Title}\nThe words.\n\\end{frame}\n"
            "\\section{Results}\n\\begin{frame}{Other}\nThe data.\n\\end{frame}",
            "\\usetheme{Berkeley}\n",
            "beamer",
        )
        self.holds(text, "Results", "\\section{Results}")

    @pytest.mark.xfail(strict=True, raises=AssertionError, reason="words that stand twice on one line are left out")
    @needs_tex(*TOOLS)
    def test_a_running_head_given_twice_is_from_its_markboth(self):
        """\\markboth{X}{X} gives left and right pages one head; that both stand on one line leaves the line known."""
        text = article("\\markboth{Running title}{Running title}\nThe text goes on.", "\\pagestyle{myheadings}\n")
        self.holds(text, "Running", "\\markboth")

    @pytest.mark.xfail(strict=True, raises=AssertionError, reason="a verbatim line of signs only is passed over")
    @needs_tex(*TOOLS)
    def test_a_verbatim_line_of_signs_is_among_the_lines_said(self):
        """A lone brace has nothing to look for, but the lines around it leave one place: its own."""
        text = article("\\begin{verbatim}\nint main() {\n}}\nreturn data;\n\\end{verbatim}")
        self.holds(text, "}}", "}}")

    @pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="a repeated display is looked for from the paragraph's start"
    )
    @needs_tex(*TOOLS)
    def test_a_repeated_display_is_not_given_the_line_of_the_first(self):
        """Text stands between the two displays, so the second is not from above that text."""
        display = "\\begin{equation}\nx = y%s\n\\end{equation}"
        text = article("Some words.\n%s\nand more\n%s\nThe end." % (display % " % one", display % " % two"))
        self.assertNotIn(line_of(text, "% one"), lines_said(text, "x", nth=1))

    @pytest.mark.xfail(strict=True, raises=UnicodeDecodeError, reason="pdftotext's output is read as strict UTF-8")
    @needs_tex(*TOOLS)
    def test_a_title_with_an_emoji_leaves_the_words_readable(self):
        """Poppler writes an emoji of the PDF's title as two surrogates, which UTF-8 does not allow."""
        title = "\\pdfinfo{/Title <FEFF0041D83DDE04>}\n"
        self.holds(article("The first words.", title), "words.", "The first words.")

    @pytest.mark.xfail(strict=True, raises=AssertionError, reason="a name of few letters is too light to be looked for")
    @needs_tex(*TOOLS)
    def test_a_short_second_author_of_a_slide_is_found(self):
        """The one line that says "Bob More" wrote it, however short the name is."""
        preamble = "\\title{Data model}\n\\author{Ann Other \\and Bob More}\n\\date{}\n"
        text = article("\\begin{frame}\n\\titlepage\n\\end{frame}", preamble, "beamer")
        self.holds(text, "Bob", "Bob More")

    @pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="a page with more head than text is taken for a slide"
    )
    @needs_tex(*TOOLS)
    def test_the_text_of_a_nearly_empty_last_page_is_found(self):
        """A last page may hold one word under its running head, and the paragraph's own nodes tell its line."""
        text = article(
            "The text goes on.\n\\newpage\nMore of it.\n\\newpage\nMore.",
            "\\pagestyle{myheadings}\n\\markright{Running title}\n",
        )
        self.holds(text, "More.", "More.")

    @pytest.mark.xfail(strict=True, raises=AssertionError, reason="a command quoted between bars is read as given")
    @needs_tex(*TOOLS)
    def test_text_after_a_command_quoted_between_bars_is_found(self):
        """Manuals quote with shortvrb's |...|, where \\label{ prints and takes nothing that follows."""
        text = article(
            "Use |\\label{| to start it, the\nauthors of it follow\nthe guide, then |}| here.",
            "\\usepackage{shortvrb}\n\\MakeShortVerb{|}\n",
        )
        self.holds(text, "authors", "authors of it")

    @pytest.mark.xfail(strict=True, raises=AssertionError, reason="a kept text that stands on two lines is given up")
    @needs_tex(*TOOLS)
    def test_an_address_that_two_authors_share_is_from_their_lines(self):
        """amsart prints the addresses when the paper ends; the same one twice came from the two lines that write it, and
        not from \\maketitle's."""
        text = article(
            "\n\\maketitle\nThe text.",
            "\\title{Data model}\n\\author{Ann Other}\n\\address{Department of Data}\n"
            "\\author{Bob More}\n\\address{Department of Data} % two\n",
            "amsart",
        )
        self.holds(text, "Department", "% two", nth=1)

    @pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="a note's mark takes the box to the line of \\maketitle"
    )
    @needs_tex(*TOOLS)
    def test_a_box_over_a_note_of_the_title_is_on_the_line_of_the_note(self):
        """All words of the note are from the line of \\thanks; the mark TeX printed before them is no reason for more."""
        text = article(
            "\n\\maketitle\nThe text.",
            "\\title{Data model\\thanks{This work was paid for by many.}}\n\\author{Ann Other}\n\\date{May 2001}\n",
        )
        (page,) = pages_of(text)
        first, last = (next(w for w in page.words if w.text == said) for said in ("This", "many."))
        box = first.left - 15, first.top - 1, last.right + 1, last.bottom + 1
        held = [
            PrintedWord(len(word.text), is_number(word), came, side)
            for word, came, side in zip(page.words, page.came, sides(page.words, *box), strict=True)
        ]
        said, line = box_lines(held, page.order), line_of(text, "This work")
        self.assertIsInstance(said, OnLines)
        self.assertEqual((line, line), (said.lo, said.hi))
