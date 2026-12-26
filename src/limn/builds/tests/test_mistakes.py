"""What a build says of a mistake in the manuscript: its file, its line and its words (docs/handbook/build-sync.md §오류의 자리).

Each manuscript here holds one mistake people make, at a known line, and is built by the real latexmk. TeX notices many
of them far below, in another file or in its own packages; the answer names the line a person has to change.
"""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from limn.builds import latex_build
from limn.builds.completion import build_errors, finished_state
from limn.builds.document_store import BuildConfig
from limn.runtime.documents import Doc, RunPaths

from helpers import needs_tex

HEAD = "\\documentclass{article}\n\\usepackage{graphicx}\n\\begin{document}\nFirst words.\n\n"  # five lines
TAIL = "\nLast words.\n\\end{document}\n"
AROUND = HEAD + "\\input{parts/one}\n" + TAIL
BIB = "@book{a,\n  title = {Heat},\n  author = {Doe, J.},\n  publisher = {Pump},\n  year = {2001}\n}\n"
CITING = HEAD + "See \\cite{a}.\n\\bibliographystyle{plain}\n\\bibliography{refs}\n" + TAIL

# name -> (the files of the manuscript, the line the first error names, what its message begins with)
MISTAKES: dict[str, tuple[dict[str, str], int | None, str]] = {
    "a misspelt command": (
        {"main.tex": HEAD + "A \\misspelt word.\n" + TAIL},
        6,
        "Undefined control sequence. \\misspelt",
    ),
    "in an included file": (
        {"main.tex": AROUND, "parts/one.tex": "One.\n\nA \\misspelt word.\n"},
        3,
        "parts/one.tex: Undefined control sequence. \\misspelt",
    ),
    "in a file an included file reads": (
        {"main.tex": AROUND, "parts/one.tex": "One.\n\\input{parts/two}\n", "parts/two.tex": "Two.\n\nR & D\n"},
        3,
        "parts/two.tex: Misplaced alignment tab character &.",
    ),
    "in a macro of the preamble": (
        {"main.tex": "\\newcommand{\\ours}{a \\misspelt word}\n" + HEAD + "Here \\ours.\n" + TAIL},
        1,
        "Undefined control sequence. \\misspelt",
    ),
    "a brace open to the end of the file": (
        {"main.tex": HEAD + "A \\footnote{note\nthat goes on.\n\nMore words.\n" + TAIL},
        6,
        "File ended while scanning use of \\@footnotetext",
    ),
    "a brace open to the end of an included file": (
        {"main.tex": AROUND, "parts/one.tex": "One.\n\nA \\footnote{note\nthat goes on.\n\nMore.\n"},
        3,
        "parts/one.tex: File ended while scanning use of \\@footnotetext",
    ),
    "a brace open at the end of a paragraph": (
        {"main.tex": HEAD + "Some \\label{words\nand more\nof them.\n\nNext \\textbf{one}.\n" + TAIL},
        6,
        "Paragraph ended before \\label",
    ),
    "a brace open at the end of an environment": (
        {"main.tex": HEAD + "\\begin{center}\n{\\itshape words\nand more\n\\end{center}\n" + TAIL},
        7,
        "Missing } inserted.",
    ),
    "a dollar open at the end of a paragraph": (
        {"main.tex": HEAD + "Let $x + 1 be\nthe sum\nof both.\n\nNext.\n" + TAIL},
        6,
        "Missing $ inserted.",
    ),
    "an environment open to the end of the document": (
        {"main.tex": HEAD + "\\begin{itemize}\n\\item one\n\nWords.\n" + TAIL},
        6,
        "LaTeX Error: \\begin{itemize} on input line 6 ended by \\end{document}.",
    ),
    "an environment of an included file open to the end of the document": (
        {"main.tex": AROUND, "parts/one.tex": "One.\n\n\\begin{itemize}\n\\item one\n\nWords.\n"},
        3,
        "parts/one.tex: LaTeX Error: \\begin{itemize} on input line 3 ended by \\end{document}.",
    ),
    "an end that ends nothing": (
        {"main.tex": HEAD + "\\begin{center}\nwords\n\\end{quote}\n" + TAIL},
        8,
        "LaTeX Error: \\begin{center} on input line 6 ended by \\end{quote}.",
    ),
    "a missing file": (
        {"main.tex": HEAD + "\\input{parts/none}\n" + TAIL},
        6,
        "LaTeX Error: File `parts/none.tex' not found.",
    ),
    "a missing package": (
        {"main.tex": "\\documentclass{article}\n\\usepackage{nosuchpackage}\n" + HEAD.split("\n", 1)[1] + TAIL},
        2,
        "LaTeX Error: File `nosuchpackage.sty' not found.",
    ),
    "an option a package does not know": (
        {"main.tex": "\\documentclass{article}\n\\usepackage[nosuchoption]{array}\n\n" + HEAD.split("\n", 1)[1] + TAIL},
        2,
        "LaTeX Error: Unknown option `nosuchoption' for package `array'.",
    ),
    "a package loaded twice": (
        {"main.tex": HEAD.replace("{graphicx}\n", "{graphicx}\n\\usepackage[draft]{graphicx}\n\n") + "Words.\n" + TAIL},
        3,
        "LaTeX Error: Option clash for package graphicx.",
    ),
    "no end of the document": (
        {"main.tex": HEAD + "Words.\n"},
        6,
        "Emergency stop. (job aborted, no legal \\end found)",
    ),
    "a comma missing in the bibliography": (
        {"main.tex": CITING, "refs.bib": BIB.replace("J.},", "J.}")},
        3,
        "refs.bib: I was expecting a `,' or a `}'",
    ),
    "a brace missing in the bibliography": (
        {"main.tex": CITING, "refs.bib": BIB.replace("{Heat}", "{Heat") + "\n@book{b,\n  title = {Cold}\n}\n"},
        2,
        "refs.bib: I was expecting a `,' or a `}'",
    ),
    "a misspelt command in the bibliography": (
        {"main.tex": CITING, "refs.bib": BIB.replace("{Heat}", "{\\misspelt{} Heat}")},
        2,
        "refs.bib: Undefined control sequence. \\misspelt",
    ),
    "a sign in the bibliography": (
        {"main.tex": CITING, "refs.bib": BIB.replace("{Pump}", "{R&D Pump}")},
        4,
        "refs.bib: Misplaced alignment tab character &.",
    ),
    "a bibliography style that is not there": (
        {"main.tex": CITING.replace("{plain}", "{nosuchstyle}"), "refs.bib": BIB},
        7,
        "I couldn't open style file nosuchstyle.bst",
    ),
    "a bibliography that is not there": (
        {"main.tex": CITING.replace("{refs}", "{nosuchbib}"), "refs.bib": BIB},
        8,
        "I couldn't open database file nosuchbib.bib",
    ),
}


def build(root: Path, files: dict[str, str]):
    """The outcome of building the manuscript that files make in the folder root, its main file main.tex."""
    src = root / "ms"
    for rel, text in files.items():
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_text(text, encoding="utf-8")
    state = root / "state"
    doc = Doc("m", "m", "tex", src, src / "main.tex", paths=RunPaths(src, src / "main.tex", state))
    return latex_build.compile_tex(doc, BuildConfig(state=state, dpi=30, timeout=60), None)


class RealMistakes(unittest.TestCase):
    """The first error of a build of the real latexmk."""

    @needs_tex("latexmk", "pdflatex", "bibtex", "pdftoppm", "pdfinfo")
    def test_the_first_error_names_the_file_and_the_line_to_change(self):
        """The line is the mistake's own, the message names the file when it is not the main one, and a build whose
        bibliography failed is no clean build."""
        with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(6) as pool:
            built = {
                name: pool.submit(build, Path(tmp) / str(n), files)
                for n, (name, (files, _line, _says)) in enumerate(MISTAKES.items())
            }
            for name, (_files, line, says) in MISTAKES.items():
                with self.subTest(mistake=name):
                    result = built[name].result()
                    self.assertNotEqual(finished_state(result), "ok")
                    first = build_errors(result)[0]
                    self.assertEqual((first["line"], first["msg"][: len(says)]), (line, says))
