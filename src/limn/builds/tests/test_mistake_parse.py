"""From what TeX, BibTeX and biber print to the line a person has to change, without running them.

The logs are cut from real runs with the switches of limn.builds.latexmk_service; the runs themselves are in
test_mistakes.py.
"""

import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import example, given, settings, strategies as st

from limn.builds import latex_errors_queries, mistake_parse, tex_log_parse
from limn.platform.text import split_lines

from helpers_cpu import cpu_budget


def told(log: str, files: dict[str, str], main: str = "main.tex", **said: object) -> list[tuple[int | None, str]]:
    """The line and the words of each error a TeX log tells of the manuscript files, its main file main."""
    lines = {name: split_lines(text) for name, text in files.items()}
    manuscript = mistake_parse.Manuscript(lines, main, **said)
    errors = mistake_parse.mistakes(
        tex_log_parse.tex_errors(log.splitlines(), lambda name: name.removeprefix("./") in {*files, "main.bbl"}),
        manuscript,
    )
    return [(error["line"], error["msg"]) for error in errors]


FRAME = """\\documentclass{beamer}
\\begin{document}
\\begin{frame}{Title}
  Some words here

  a sample of R&D in winter
  and more $x + 1 words

\\end{frame}
\\end{document}
"""


class WholeFrame(unittest.TestCase):
    """beamer reads a frame to its end before TeX sets it, so every error in one is reported at the \\end{frame}."""

    def test_the_line_is_that_of_the_text_tex_shows(self):
        """The text TeX shows before the place it stopped at is found in the frame."""
        log = (
            "./main.tex:9: Misplaced alignment tab character &.\n"
            "\\beamer@doifinframe ...de}{Title} Some words here \\par a sample of R&\n"
            "                                                  D in winter and more \\ETC.\n"
            "l.9 \\end{frame}\n"
        )
        self.assertEqual(told(log, {"main.tex": FRAME}), [(6, "Misplaced alignment tab character &.")])

    def test_a_dollar_sign_is_looked_for_in_the_paragraph_tex_shows(self):
        """TeX misses the closing dollar at the end of a paragraph, and that paragraph holds one dollar sign."""
        log = (
            "./main.tex:9: Missing $ inserted.\n<inserted text> \n                $\n"
            "\\beamer@doifinframe ... R&D in winter and more $x + 1 words \\par \n"
            "                                                  \n"
            "l.9 \\end{frame}\n"
        )
        self.assertEqual(told(log, {"main.tex": FRAME.replace("words\n\n\\end", "words\nof it\n\n\\end")})[0][0], 7)

    def test_text_that_stands_twice_in_the_frame_moves_nothing(self):
        """Of two places with the text TeX shows either may be the one: the line stays TeX's own."""
        log = (
            "./main.tex:10: Misplaced alignment tab character &.\n"
            "<argument> a sample of R&\n"
            "                        D in winter\n"
            "l.10 \\end{frame}\n"
        )
        twice = FRAME.replace("  Some words here\n", "  a sample of R&D in winter\n\n")
        self.assertEqual(told(log, {"main.tex": twice}), [(10, "Misplaced alignment tab character &.")])

    def test_the_command_an_error_names_is_looked_for_in_the_frame(self):
        """Without any text of TeX's, the one command the message is about shows the line; of two neither does."""
        log = "./main.tex:8: LaTeX Error: Environment itemise undefined.\n\nl.8 \\end{frame}\n"
        frame = FRAME.replace("  Some words here\n", "  \\begin{itemise}\n")
        self.assertEqual(told(log, {"main.tex": frame})[0][0], 4)
        self.assertEqual(told(log, {"main.tex": frame.replace("  and more", "  \\begin{itemise}")})[0][0], 8)

    def test_the_widest_row_of_a_table_has_the_cell_too_many(self):
        """Only one row of the frame's table is wider than the others."""
        table = "\\begin{tabular}{ll}\n  a & b \\\\\n  c & d & e \\\\\n  f & g\n\\end{tabular}\n"
        log = "./main.tex:12: Extra alignment tab has been changed to \\cr.\n<recently read> \\endtemplate \n\nl.12 \\end{frame}\n"
        self.assertEqual(
            told(log, {"main.tex": FRAME.replace("  Some words here\n", table).replace("R&D", "RD")})[0][0], 6
        )

    def test_an_environment_named_by_the_line_of_its_frames_end(self):
        """The number LaTeX prints for a \\begin in a frame is that of the frame's end: the one left open is meant."""
        log = (
            "./main.tex:9: LaTeX Error: \\begin{itemize} on input line 9 ended by \\end{beamer@framepauses}.\n\n"
            "l.9 \\end{frame}\n"
        )
        frame = FRAME.replace("  Some words here\n", "  \\begin{itemize}\n")
        self.assertEqual(told(log, {"main.tex": frame})[0][0], 4)

    def test_a_frame_that_is_never_closed(self):
        """beamer reads to the end of the file and shows nothing of it: the brace, or the frame, that nothing closes."""
        log = "Runaway argument?\n \n! File ended while scanning use of \\frame.\n<*> main.tex\n"
        brace = FRAME.replace("Some words", "Some \\textbf{words")
        self.assertEqual(told(log, {"main.tex": brace})[0][0], 4)
        self.assertEqual(told(log, {"main.tex": FRAME.replace("\\end{frame}\n", "")})[0][0], 3)


class ReadLate(unittest.TestCase):
    """Mistakes TeX comes to only after their line."""

    def test_the_end_of_a_file_is_no_place_of_a_mistake(self):
        """A runaway argument whose beginning cannot be found leaves the line open: the end of the file has no fault."""
        log = (
            "Runaway argument?\n{words that no line has \\ETC.\n"
            "./main.tex:4: File ended while scanning use of \\foo.\nl.4 \\input{one}\n"
        )
        text = "\\documentclass{article}\n\\begin{document}\nWords.\n\\input{one}\n\\end{document}\n"
        self.assertEqual(told(log, {"main.tex": text}), [(None, "File ended while scanning use of \\foo.")])

    def test_a_runaway_argument_cut_in_the_middle_of_a_letter(self):
        """pdfTeX cuts what it shows at a byte, which may be inside a Korean letter."""
        log = "Runaway argument?\n{겨울 동안 측정한 결과 축열\ufffd\\ETC.\n! File ended while scanning use of \\@footnotetext.\n"
        text = "\\begin{document}\n건물의\n부하\\footnote{겨울 동안 측정한 결과 축열 용량이\n커진다.\n\n{\n\\end{document}\n"
        self.assertEqual(told(log, {"main.tex": text})[0][0], 3)

    def test_a_line_break_that_ends_no_line(self):
        """LaTeX looks past \\\\ for a star or a length before it finds that there is no line to end."""
        log = "./main.tex:4: LaTeX Error: There's no line here to end.\n\nl.4 N\n      ext words.\n"
        text = "\\begin{document}\n\n\\\\\nNext words.\n\\end{document}\n"
        self.assertEqual(told(log, {"main.tex": text})[0][0], 3)

    def test_a_subscript_in_a_table_that_is_read_whole(self):
        """tabularx reads its rows as one argument; one sign of them stands outside a formula."""
        table = (
            "\\begin{tabularx}{\\linewidth}{lX}\n  a & $b_1$ \\\\\n  c & d_e \\\\\n  \\ref{f_g} & h\n\\end{tabularx}\n"
        )
        log = "./main.tex:6: Missing $ inserted.\n<inserted text> \n                $\nl.6 \\end{tabularx}\n"
        self.assertEqual(told(log, {"main.tex": "\\begin{document}\n" + table})[0][0], 4)

    def test_the_same_line_of_another_file_opens_an_environment_too(self):
        """LaTeX names no file for a \\begin; of two files with one in that line the unclosed one is meant."""
        log = "./main.tex:5: LaTeX Error: \\begin{center} on input line 2 ended by \\end{document}.\n\nl.5 \\end{document}\n"
        main = "\\begin{document}\n\\begin{center}\na\\end{center}\n\\input{one}\n\\end{document}\n"
        files = {"main.tex": main, "one.tex": "One.\n\\begin{center}\nTwo.\n"}
        self.assertEqual(
            told(log, files)[0], (2, "one.tex: LaTeX Error: \\begin{center} on input line 2 ended by \\end{document}.")
        )

    def test_an_environment_opened_in_another_file_is_found_there(self):
        """The \\end that TeX stops at stands in a file whose line of that number opens nothing."""
        log = (
            "./main.tex:4: LaTeX Error: \\begin{itemize} on input line 2 ended by \\end{center}.\n\nl.4 \\end{center}\n"
        )
        main = "\\begin{document}\n\\begin{center}\n\\input{one}\n\\end{center}\n\\end{document}\n"
        files = {"main.tex": main, "one.tex": "One.\n\\begin{itemize}\n\\item Two.\n"}
        self.assertEqual(
            told(log, files)[0], (2, "one.tex: LaTeX Error: \\begin{itemize} on input line 2 ended by \\end{center}.")
        )

    def test_the_text_of_a_command_of_the_manuscript(self):
        """An error in what a command prints is in the line that defines it, not where the command is used."""
        log = (
            "./main.tex:4: Misplaced alignment tab character &.\n\\ours ->call it R&\n                  D here\n"
            "l.4 A \\ours\n           {} b\n"
        )
        text = "\\newcommand{\\ours}{call it R&D here}\n\\begin{document}\n\nA \\ours{} b\n\\end{document}\n"
        self.assertEqual(told(log, {"main.tex": text})[0][0], 1)


class Bibliography(unittest.TestCase):
    """Mistakes in a .bib and those of the tools that read it."""

    BIB = "@book{a,\n  title = {Heat},\n  publisher = {R&D Pump}\n}\n@book{b,\n  title = {R&D of Pumps}\n}\n"

    def test_an_entry_that_biblatex_prints(self):
        """biblatex sets the entries where the document asks for them: the text TeX shows is a .bib's."""
        log = "./main.tex:2: Misplaced alignment tab character &.\n<argument> R&\n             D of Pumps\nl.2 \\printbibliography\n"
        files = {"main.tex": "\\begin{document}\n\\printbibliography\n\\end{document}\n", "refs.bib": self.BIB}
        self.assertEqual(told(log, files), [(6, "refs.bib: Misplaced alignment tab character &.")])

    def test_a_line_of_a_bbl_is_the_entry_it_was_made_of(self):
        """An error in the .bbl names the .bib: the line with the text, or the entry's first one."""
        files = {"main.tex": "\\bibliography{refs}\n", "refs.bib": self.BIB}
        made = {"main.bbl": ["\\bibitem{a}", "{\\em Heat}.", "\\newblock R&D Pump, 2001."]}
        log = "./main.bbl:3: Misplaced alignment tab character &.\nl.3 \\newblock R&\n               D Pump, 2001.\n"
        self.assertEqual(told(log, files, made=made)[0][0], 3)
        self.assertEqual(told(log.replace("R&", "=").replace("D Pump, 2001", ""), files, made=made)[0][0], 1)

    def test_the_reports_of_bibtex_and_biber(self):
        """Errors have the file and the line the tool names; warnings are none."""
        bibtex = (
            "This is BibTeX, Version 0.99d\nI was expecting a `,' or a `}'---line 4 of file refs.bib\n :   year = {2001}\n"
            "Warning--empty journal in b\n--line 9 of file refs.bib\n"
            "I couldn't open style file nosuch.bst\n---line 3 of file main.aux\n"
        )
        errors = tex_log_parse.bibliography_errors(bibtex)
        self.assertEqual(
            [(error.message, error.file, error.line) for error in errors],
            [
                ("I was expecting a `,' or a `}'", "refs.bib", 4),
                ("I couldn't open style file nosuch.bst", "main.aux", 3),
            ],
        )
        biber = (
            "[10] Biber.pm:4504> INFO - Found BibTeX data source 'bib/refs.bib'\n"
            "[20] Utils.pm:411> WARN - Entry 'b' has no title\n"
            '[30] Utils.pm:428> ERROR - BibTeX subsystem: /tmp/x/refs_1.utf8, line 7, syntax error: found "year"\n'
        )
        [error] = tex_log_parse.bibliography_errors(biber)
        self.assertEqual((error.message, error.file, error.line), ('syntax error: found "year"', "bib/refs.bib", 7))

    def test_an_error_biber_names_no_place_of_keeps_its_words(self):
        """What is wrong with the run itself has neither a file nor a line, also behind the name of a source."""
        report = (
            "[10] Biber.pm:4504> INFO - Found BibTeX data source 'refs.bib'\n"
            "[20] Utils.pm:428> ERROR - Cannot find 'other.bib'!\n"
        )
        [error] = tex_log_parse.bibliography_errors(report)
        self.assertEqual((error.message, error.file, error.line), ("Cannot find 'other.bib'!", None, None))

    def test_a_brace_that_hides_the_rest_of_a_bib_is_found_from_its_end(self):
        """biber reads to the end of the file for the brace, and names the line after the last."""
        report = (
            "[1] Biber.pm:1> INFO - Found BibTeX data source 'refs.bib'\n"
            "[2] Utils.pm:1> ERROR - BibTeX subsystem: /tmp/x.utf8, line 4, syntax error: at end of input, expected end\n"
        )
        bib = ["@book{a,", "  title = {Heat,", "}"]
        manuscript = mistake_parse.Manuscript({"main.tex": [], "refs.bib": bib}, main="main.tex")
        errors = tex_log_parse.bibliography_errors(report)
        self.assertEqual(mistake_parse.mistakes(errors, manuscript)[0]["line"], 2)

    def test_a_missing_bib_is_an_error_when_a_citation_lacks_it(self):
        """latexmk runs no BibTeX when a .bib is missing. A manuscript that cites nothing loses nothing by it."""
        vetoed = (
            "Latexmk: Bibliography file(s) not all found, and the rule is only to use bibtex/biber if all .bib files exist,\n"
            "but the following didn't:\n  refs.bib\n  more.bib\n"
        )
        cited = "LaTeX Warning: Citation `a' on page 1 undefined on input line 6.\n"
        found = [error.message for error in tex_log_parse.missing_databases(vetoed + cited)]
        self.assertEqual(found, ["I couldn't open database file refs.bib", "I couldn't open database file more.bib"])
        self.assertEqual(tex_log_parse.missing_databases(vetoed), [])

    def test_a_style_an_aux_file_asks_for_is_asked_for_by_the_manuscript(self):
        """BibTeX names the .aux, which nobody edits; its name is no package either."""
        error = tex_log_parse.LoggedError("I couldn't open style file nosuch.bst", "book.aux", 1)
        text = ["\\documentclass{book}", "\\begin{document}", "\\bibliographystyle{nosuch}"]
        manuscript = mistake_parse.Manuscript({"book.tex": text}, "book.tex")
        self.assertEqual(mistake_parse.mistakes([error], manuscript)[0]["line"], 3)


# Pieces the rules of mistake_parse look for, whole and broken, put together to sources and to what TeX shows of them.
_PIECES = st.sampled_from(
    [
        r"\begin{",
        r"\end{",
        r"document}",
        r"frame}",
        r"align}",
        r"tabular}",
        r"{",
        r"}",
        r"$",
        r"$$",
        r"\\",
        r"&",
        r"%",
        r"#",
        r"_",
        r"^",
        r"\foo",
        r"\par",
        r"\item",
        r"\left",
        r"\caption{",
        r"\usepackage[",
        r"a",
        r"]",
        r"[",
    ]
    + [" ", "\\verb|", "\\bibitem{k}", "@article{k,", "\\frame", "가", "\ue001", "\\"]
)
_LINES = st.lists(st.lists(_PIECES, max_size=8).map("".join), max_size=12)
MANUSCRIPTS = st.dictionaries(st.sampled_from(["main.tex", "a/one.tex", "r.bib"]), _LINES, min_size=1)
_SHOWN = st.lists(_PIECES, max_size=5).map("".join)
ERRORS = st.builds(
    tex_log_parse.LoggedError,
    st.sampled_from(
        [
            "Undefined control sequence. \\foo",
            "Missing $ inserted.",
            "File ended while scanning use of \\frame.",
            "File ended while scanning use of \\foo.",
            "Paragraph ended before \\foo was complete.",
            "LaTeX Error: \\begin{align} on input line 3 ended by \\end{document}.",
            "LaTeX Error: \\begin{frame} on input line 0 ended by \\end{frame}.",
            "Extra alignment tab has been changed to \\cr.",
            "LaTeX Error: Lonely \\item--perhaps a missing list environment.",
            "LaTeX Error: Environment ( undefined.",
            "LaTeX Error: Option clash for package a.",
        ]
    ),
    st.sampled_from([None, "main.tex", "./a/one.tex", "r.bib", "main.bbl", "/usr/x.sty"]),
    st.sampled_from([None, 0, 1, 2, 5, 12, 13, 99]),
    _SHOWN,
    _SHOWN,
    _SHOWN,
    _SHOWN,
    st.sampled_from(["", "\\foo", "\\"]),
)


class NamedPlaces(unittest.TestCase):
    """Errors in the form <file>:<line>: <words>, which latexmk's -file-line-error asks for."""

    def test_a_line_a_manuscript_prints_itself_is_no_error(self):
        """Only the name of a file TeX read makes such a line an error."""
        self.assertEqual(told("Chapter:12: printed by hand\nsee x.tex:3: too\n", {"main.tex": "Words.\n"}), [])

    def test_a_file_outside_the_manuscript_gives_its_name_and_no_line(self):
        """A line number of a package would be taken for one of the manuscript."""
        log = "/opt/tex/odd.sty:512: Undefined control sequence.\n<argument> \\nosuch \n\nl.512 \\x\n"
        errors = mistake_parse.mistakes(
            tex_log_parse.tex_errors(log.splitlines(), lambda _name: True),
            mistake_parse.Manuscript({"main.tex": ["Words."]}),
        )
        self.assertEqual(errors, [{"line": None, "msg": "odd.sty: Undefined control sequence. \\nosuch"}])

    def test_a_line_that_the_file_has_not_is_not_named(self):
        """Line 0, and a line past the end of a file that became shorter while it was built, are no place to look at. The
        line after the last is what a tool says that has read all of a file, and is the last."""
        manuscript = mistake_parse.Manuscript({"main.tex": ["Words."], "none.tex": []}, main="main.tex")
        for file, line in (("main.tex", 0), ("main.tex", 3), ("none.tex", 1)):
            error = tex_log_parse.LoggedError("Missing $ inserted.", file, line, shown="words \\par")
            with self.subTest(file=file, line=line):
                self.assertIsNone(mistake_parse.mistakes([error], manuscript)[0]["line"])
        after = tex_log_parse.LoggedError("Missing $ inserted.", "main.tex", 2)
        self.assertEqual(mistake_parse.mistakes([after], manuscript)[0]["line"], 1)

    @settings(max_examples=300, deadline=None)
    @given(MANUSCRIPTS, st.lists(ERRORS, max_size=5))
    def test_every_error_of_every_manuscript_has_an_answer(self, files, errors):
        """Whatever the sources hold and the tools say, each error is answered, with a line its file has or with none."""
        manuscript = mistake_parse.Manuscript(files, main="main.tex", made={"main.bbl": ["\\bibitem{k}", "a"]})
        answers = mistake_parse.mistakes(errors, manuscript)
        self.assertEqual(len(answers), len(errors))
        longest = max(map(len, files.values()), default=0)
        for error, answer in zip(errors, answers, strict=True):
            self.assertIn(error.message, answer["msg"])
            if error.file is not None and answer["line"] is not None:
                self.assertIn(answer["line"], range(1, longest + 1))

    def test_what_nothing_closes_is_looked_through_once(self):
        """The time grows with the size of a source, also when it is full of brackets and braces that nothing closes."""
        many = 60_000
        for source, said in (
            (["\\usepackage["] * many, {"message": "LaTeX Error: Option clash for package a."}),
            (["{a" * (many // 3)], {"message": "Paragraph ended before \\a was complete.", "runaway": "{z"}),
            (["\\ref[" * many + "\\end{align}"], {"message": "Missing $ inserted.", "stopped": "\\end{align}"}),
        ):
            manuscript = mistake_parse.Manuscript({"main.tex": source}, main="main.tex")
            error = tex_log_parse.LoggedError(file="main.tex", line=len(source), **said)
            with self.subTest(said["message"]):
                start = time.process_time()
                mistake_parse.mistakes([error], manuscript)
                self.assertLess(time.process_time() - start, cpu_budget(1.5))

    @given(
        st.lists(
            st.sampled_from(
                [
                    "./a.tex:3: e",
                    "a.tex:4:",
                    "! f",
                    "l.7 x",
                    "",
                    "b.tex:3: no",
                    "Runaway argument?",
                    "{words",
                    ":1: ",
                    "z" * 1024,
                ]
            )
        ),
        st.integers(1, 40),
        st.booleans(),
    )
    @example(["{words", "./a.tex:3: e", "l.7 x"], 13, True)
    def test_the_search_through_a_log_finds_the_errors_of_all_its_lines(self, lines, block, ended):
        """The errors found in a log's file are those of all its lines, wherever a block of the search ends."""

        def is_read(name: str) -> bool:
            return name in ("./a.tex", "a.tex")

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(latex_errors_queries, "LOG_BLOCK", block):
            log = Path(tmp) / "main.log"
            log.write_text("\n".join(lines) + "\n" * ended, encoding="utf-8")
            found = tex_log_parse.tex_errors(latex_errors_queries.error_lines(log, is_read), is_read)
        self.assertEqual(found, tex_log_parse.tex_errors(lines, is_read))
