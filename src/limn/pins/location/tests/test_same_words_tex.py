"""Words that a manuscript holds twice, on real builds: the range answered for a box holds the line each was printed from.

Each document is one that two readers of the search made to mislead it: the same words stand in a caption, a note, a
macro, a condition or a copied file, and only the order of the page, or nothing at all, tells which of them is printed.
The oracle is written by hand: a line that starts with the sign of TRUE is one that the words in the box came from. Where
nothing on the page tells two places apart, the answer has to say that there is another.

Run: uv run pytest -q src/limn/pins/location/tests/test_same_words_tex.py
"""

import subprocess
import tempfile
import unittest
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from limn.pins.location import source
from limn.pins.location.box_lines_rules import (
    AmongLines,
    CalledOn,
    OnLines,
    TracedWord,
    box_lines,
    is_number,
    sides,
)
from limn.platform.traced_pages import TracedPages

from helpers import needs_tex

TRUE = "»"
HYPERREF = "\\usepackage{hyperref}\n"
TOPIC = "\\newcommand{\\topic}{thermal balance model}\n"
DRAFT = "\\newif\\ifdraft\n\\draftfalse\n"
FIGURE = "\\begin{figure}[%s]\n%s\n\\end{figure}\n"
LISTED = "See the List of Figures in the appendix.\n\n\\newpage\n»Our \\listfigurename\\ is concise.\n\n"


@dataclass(frozen=True, slots=True)
class Case:
    """A document and a box on it: around all printings, below `below` points on `page`, of the words `boxed`. runs: how
    often TeX is run, so that references print; beside: the other files of the manuscript."""

    name: str
    body: str
    boxed: str
    preamble: str = ""
    page: int = 1
    runs: int = 1
    below: float = 0.0
    beside: dict[str, str] = field(default_factory=dict)

    @property
    def written(self) -> str:
        """The main file, with the sign of TRUE still in it."""
        return f"\\documentclass{{article}}\n{self.preamble}\\begin{{document}}\n{self.body}\n\\end{{document}}\n"

    @property
    def true(self) -> set[int]:
        """The lines that the words in the box came from."""
        return {number for number, line in enumerate(self.written.split("\n"), 1) if line.startswith(TRUE)}


CASES = (
    Case(
        "a caption that floats past the item with its words",
        FIGURE % ("p", "\\caption{Thermal balance}") + "\\begin{enumerate}\n»\\item Thermal balance\n\\end{enumerate}",
        "Thermal balance",
    ),
    Case(
        "a caption in each branch of a condition",
        "Intro.\n\\ifdraft\n%s\\else\n%s\\fi"
        % (FIGURE % ("t", "\\caption{Same caption text}"), FIGURE % ("t", "»\\caption{Same caption text}")),
        "Same caption text",
        DRAFT,
    ),
    Case(
        "a note in each branch of a condition",
        "Intro \\ifdraft one\\footnote{Same note text}\n»\\else two\\footnote{Same note text}\\fi",
        "Same note text",
        DRAFT,
    ),
    Case(
        "a figure on the next page and a table with its caption",
        "Intro.\n%s\\begin{table}[t]\n»\\caption{Same caption text}\n\\end{table}\nMore."
        % (FIGURE % ("p", "\\caption{Same caption text}")),
        "Same caption text",
    ),
    Case(
        "a reference that prints the title a caption repeats",
        "\\section{this model}\\label{a}\nIntro.\n\\newpage\n%s»\\nameref{a}."
        % (FIGURE % ("t", "\\caption{this model}")),
        "this model.",
        HYPERREF,
        page=2,
        runs=2,
        below=150,
    ),
    Case(
        "a macro made anew in a group above its call",
        "{\\renewcommand{\\topic}{fluid motion}\nSkip \\topic.}\n\n»Now we inspect \\topic\\ closely.\n\n\\newpage\n"
        "We study the thermal balance model in walls.",
        "thermal balance model",
        TOPIC,
    ),
    Case(
        "a macro made anew in a group, its text above it",
        "We study the thermal balance model in walls.\n\n\\newpage\n{\\renewcommand{\\topic}{fluid motion}\n"
        "Skip \\topic.}\n\n»Now we inspect \\topic\\ closely.",
        "thermal balance model",
        TOPIC,
        page=2,
    ),
    Case(
        "a macro made anew in an environment",
        "The wall.\n\\begin{center}\n\\renewcommand{\\topic}{wall mass}\n»\\topic\n\\end{center}\nWall mass is big.",
        "wall mass",
        "\\newcommand{\\topic}{heat pump}\n",
    ),
    Case(
        "a command of a package that prints a title",
        "»Now we inspect \\titleof{a} closely.\n\n\\newpage\nWe study the thermal balance model in walls.",
        "thermal balance model",
        "\\usepackage{odd}\n",
        beside={
            "odd.sty": "\\def\\titleof#1{\\csname zz#1\\endcsname}\n"
            "\\expandafter\\def\\csname zza\\endcsname{thermal balance model}\n"
        },
    ),
    Case(
        "a name of the class made anew in a condition that does not hold",
        LISTED + "\\ifnum 0=1\n\\renewcommand{\\listfigurename}{Overview}\n\\fi",
        "List of Figures",
        page=2,
    ),
    Case(
        "a name of the class made anew in a group",
        LISTED + "{\\renewcommand{\\listfigurename}{Overview}}",
        "List of Figures",
        page=2,
    ),
    Case(
        "a name of the class made anew below its call",
        LISTED + "\\renewcommand{\\listfigurename}{Overview}",
        "List of Figures",
        page=2,
    ),
    Case(
        "a note with a condition on two lengths",
        "See note.\\footnote{We check\n\\ifdim 2pt>1pt\n»the model.\n\n\\else\n\nthe model.\n\\fi\n}",
        "the model.",
    ),
    Case(
        "a note with a condition on a counter",
        "See note.\\footnote{We check\n\\ifnum\\value{flag}=0\n»the model.\n\n\\else\n\nthe model.\n\\fi\n}",
        "the model.",
        "\\newcounter{flag}\n",
    ),
    Case(
        "a caption with a condition on two lengths",
        FIGURE % ("t", "\\caption{We check\n\\ifdim 2pt>1pt\n»the model\n\\else\nthe model\n\\fi now.}"),
        "the model",
    ),
    Case(
        "a word that is spelled like a Roman number",
        "»We study the law.\n\\iftrue\n»civil\n\\else\ncivil\n\\fi",
        "We study the law. civil",
    ),
)
BESIDE_A_NOTE = "»By \\LaTeX, the heat pump works well\\footnote{The heat\n»pump} in winter."


def answer(case: Case, engine: str) -> tuple[object, list[str]]:
    """What the search answers for the box on the document as `engine` prints it, and the words in the box."""
    files = {"main.tex": case.written, **case.beside}
    texts = {name: text.replace(TRUE, "") for name, text in files.items()}
    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder).resolve()
        for name, text in texts.items():
            (home / name).write_text(text, encoding="utf-8")
        command = [engine, "-no-shell-escape", "-synctex=1", "-interaction=nonstopmode", "-halt-on-error", "main.tex"]
        for _ in range(case.runs):
            subprocess.run(command, cwd=home, check=True, capture_output=True, timeout=300)
        pdf = home / "main.pdf"
        words = source.PageWordsCache().read(pdf, case.page, None)
        page = TracedPages().read(
            pdf,
            case.page,
            lambda: words,
            lambda name: texts[Path(name).name].split("\n") if Path(name).name in texts else None,
        )
    assert page is not None
    boxed = [word for word in words if word.text in case.boxed.split() and word.top >= case.below]
    edges = (
        min(word.left for word in boxed),
        min(word.top for word in boxed),
        max(word.right for word in boxed),
        max(word.bottom for word in boxed),
    )
    where = [*sides(page.words, *edges)]
    traced = [
        TracedWord(len(word.text), is_number(word), came, side)
        for word, came, side in zip(page.words, page.came, where, strict=True)
    ]
    return box_lines(traced, page.order), [
        word.text for word, side in zip(page.words, where, strict=True) if side == "held"
    ]


class SameWordsTex(unittest.TestCase):
    """The answer for the box of each case."""

    def told(self, cases: Sequence[Case], engine: str) -> None:
        """Hold the answer for each case to its true lines: in its range, or left out with a warning."""
        with ThreadPoolExecutor(4) as pool:
            answers = pool.map(lambda case: answer(case, engine), cases)
            for case, (got, held) in zip(cases, answers, strict=True):
                with self.subTest(case.name, engine=engine, got=got):
                    self.assertLessEqual(set(case.boxed.split()), set(held))
                    assert isinstance(got, OnLines | AmongLines | CalledOn)
                    is_warned = got.is_part or isinstance(got, AmongLines) or got.also is not None
                    self.assertTrue(is_warned or case.true <= set(range(got.lo, got.hi + 1)))

    @needs_tex("pdflatex", "synctex", "pdftotext")
    def test_words_that_stand_twice_are_told_the_line_they_were_printed_from(self):
        """Every case, as pdfLaTeX prints it."""
        self.told(CASES, "pdflatex")

    @needs_tex("xelatex", "synctex", "pdftotext")
    def test_a_note_in_the_words_of_its_paragraph_is_told_its_own_lines_in_xetex(self):
        """XeTeX writes words to its record in another way, and hyperref puts the note's number in a box of its own."""
        plain = Case("a note", BESIDE_A_NOTE, "The heat pump", below=400)
        linked = Case("a linked note", plain.body, "The heat pump", HYPERREF, runs=2, below=400)
        self.told([plain, linked], "xelatex")

    @needs_tex("lualatex", "synctex", "pdftotext")
    def test_a_note_in_the_words_of_its_paragraph_is_told_its_own_lines_in_luatex(self):
        """The same with LuaTeX."""
        self.told([Case("a note", BESIDE_A_NOTE, "The heat pump", below=400)], "lualatex")

    @needs_tex("pdflatex", "synctex", "pdftotext")
    def test_a_box_over_two_files_says_that_it_leaves_the_words_of_one_out(self):
        """The range is of the file with more of the letters."""
        case = Case(
            "two files",
            "Short intro.\n\n\\input{sub}",
            "Short intro. This second paragraph comes from the included file.",
            beside={"sub.tex": "This second paragraph comes from the included file.\n"},
        )
        got, _ = answer(case, "pdflatex")
        assert isinstance(got, OnLines)
        self.assertEqual((got.lo, got.hi, got.is_part), (1, 1, True))
