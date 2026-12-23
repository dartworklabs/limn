"""A drag on words that a macro prints, and a drag on a table in a manuscript split with \\input.

Two ways a pin landed where nobody dragged (docs/handbook/domain.md §역변환이 두 경로인 이유). The words a macro prints stand in its
definition, not on the line that calls it, so the definition took the drag: a preamble line for a name in a sentence, a
macro file for an equation. And TeX sets a tabularx's X columns when the page is put out, so SyncTeX names the line and
file it is reading by then: the main file's \\end{document} for a table of another file.

MacroWords pins the pure rules, PlacedElsewhere the choice of another file with SyncTeX stubbed, and RealSplitManuscript
runs a real build.

Run: uv run pytest -q src/limn/pins/location/tests/test_macros_and_inputs.py
"""

import unittest
from collections.abc import Sequence
from unittest import mock

from hypothesis import given, strategies as st

from limn.builds import artifacts as limn_build
from limn.builds.artifacts import BuildOk
from limn.pins.location import (
    input as location_input,
    mapping,
    resolve as pick_resolve,
    source as pick_source,
)

from helpers import Base, needs_tex, needs_tex_files, pick, ps

ENVS = ("figure", "table", "equation", "align")


def traced(
    lines: Sequence[str], text: str, synctex: tuple[int, int], defined: Sequence[Sequence[str]] = ()
) -> mapping.Traced:
    """trace_range over lines for a drag that printed text, SyncTeX naming the lines synctex."""
    weights = pick_source.TokenCache().weights(text, lines, ("d.tex", 1, 1))
    found = mapping.trace_range(weights, lines, synctex, ENVS, mapping.printed_words(text), defined=defined)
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

    def test_a_macro_that_holds_text_of_the_manuscript_is_told_from_a_name(self):
        """Rows, items, a paragraph or a sentence written in a macro are read at the definition; a name, a symbol and a
        matrix, whose rows are its own environment's or argument's, are words of the line that calls the macro."""
        for text, held in (
            (r"$\Qt$ & Heat transfer rate \\ $\Tr$ & Return temperature \\", True),
            (r"Heat & Power", True),
            (r"\item First finding \item Second finding", True),
            (r"First.\par Second.", True),
            ("The tank keeps the outlet within a narrow band while the pump rests for the whole night.", True),
            ("Heron Marsh Pilot Plant", False),
            (r"\mathbf{K}_{\mathrm{cond}}", False),
            (r"\begin{pmatrix} k_a & k_b \\ k_c & k_d \end{pmatrix}", False),
            (r"\sum_{\substack{a \\ b}} x \& y", False),
            (r"\textbf{#1}} & \end{pmatrix}", True),
        ):
            with self.subTest(text=text):
                self.assertEqual(mapping.Macro("\\m", text, 1, 1).holds_text(), held)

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
        found = [(m.name, " ".join(m.text.split()), m.lo, m.hi) for m in mapping.macros_of(codes)]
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
            mapping.Macro("\\" + name(own), "".join("\\%s " % name(c) for c in calls) + "w%d" % i, i + 1, i + 1)
            for i, (own, calls) in enumerate(definitions)
        ]
        reached = set(called)
        while more := {c for own, calls in definitions if own in reached for c in calls} - reached:
            reached |= more
        found = mapping.macros_called("".join("\\%s " % name(c) for c in called), macros)
        self.assertCountEqual(
            [m.lo for m in found], [i + 1 for i, (own, _) in enumerate(definitions) if own in reached]
        )

    @given(st.lists(st.text(alphabet="\\{}[]# def%newcommand\u00e9", max_size=40), max_size=6))
    def test_any_text_defines_macros_within_its_lines(self, lines):
        """Any lines give definitions whose lines are lines of the file, never an error."""
        for macro in mapping.macros_of(lines):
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

    def picked(self, line, text, main=MAIN, macros=MACROS):
        """The file name, via and default lines of a drag that printed text, SyncTeX naming line of main.tex for it;
        score keeps the answer's."""
        self.main.write_text(main, encoding="utf-8")
        (self.src / "macros.tex").write_text(macros, encoding="utf-8")
        D = ps.APP.docs[0]
        request = location_input.PickRequest(D.dir / "pages", 1, (10.0, 20.0, 150.0, 60.0), (600.0, 800.0), None)
        with (
            mock.patch.object(pick_source, "by_synctex", return_value=(str(D.build / "main.tex"), line, line)),
            mock.patch.object(pick_source, "region_text", return_value=text),
        ):
            got = pick_resolve.pick(D, request, ps.APP.location_service.context())
        assert isinstance(got, pick_resolve.Picked), got
        self.score = got.traced.score
        return got.file.name, got.traced.via, got.traced.lo, got.traced.hi

    def test_an_equation_of_symbols_from_the_file_is_picked_at_the_equation(self):
        """Its symbols are too common in main.tex to weigh, and macros.tex names each on the line that defines it: the
        definitions of what the equation calls are no place for it."""
        self.assertEqual(self.picked(10, "Mhdr = Mref + 1 (1)"), ("main.tex", "synctex", 8, 10))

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


class HeldShare(unittest.TestCase):
    """held_share: whether a drag can be on some lines at all."""

    def test_numbers_and_words_are_held_or_not(self):
        """Numbers count as whole numbers, words in any case and in pieces, commands and comments hold nothing, and a
        drag that printed neither has no share."""
        lines = [r"2020 & 63.85 & 19.48 \\", r"Seasonal \toprule % Boiler"]
        self.assertEqual(mapping.held_share("2020 63.85", lines, 1, 1), 1.0)
        self.assertEqual(mapping.held_share("63.8 9.48", lines, 1, 1), 0.0)
        self.assertEqual(mapping.held_share("S EASONAL Boiler toprule", lines, 1, 2), 1 / 3)
        self.assertIsNone(mapping.held_share("= ( x )", lines, 1, 2))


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

    def picked(self, text, edit, words=(), box=BOX):
        """pick for box, SyncTeX naming edit(x, y) - a file and a line - at each point, the page printing text there and
        words beside it."""

        def point(_pdf, _page, x, y):
            """Record the point asked, and answer it."""
            self.asked.append((x, y))
            name, line = edit(x, y)
            return str(self.D.build / name), line

        def view(_pdf, tex, line):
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
            return pick_resolve.pick(self.D, request, ps.APP.location_service.context())

    def place(self, got):
        """The file name and default lines of an answer."""
        assert isinstance(got, pick_resolve.Picked), got
        return got.file.name, got.traced.lo, got.traced.hi

    def test_a_row_some_of_whose_points_are_in_another_file_is_picked_there(self):
        """The X column's points name main.tex:6 and the others results.tex's \\end{tabularx}: a row of numbers, which
        the file SyncTeX names most for does not hold and gives no warning for, is answered with the table."""
        got = self.picked("2020 63.85 19.48", lambda x, _y: ("main.tex", 6) if x < 110 else ("results.tex", 10))
        self.assertEqual(self.place(got), ("results.tex", 4, 11))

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
            pages = limn_build.cur_pages(self.D)
            context = ps.APP.location_service.context()
            pdf = context.builds.publication(self.D, pages.name, context.state).pdf
            words = pick_source.PageWordsCache().read(pdf, 1)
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
