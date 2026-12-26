"""limn.documents.outline - the pure parser of the outline labels a LaTeX build writes to its .aux.

Reading the .aux of the build on screen (which file, symlinks, size cap) is document_views.reads.outline_labels, tested in
test_meta.py and through the server in test_build.py and test_revisions.py. Here the parser is called directly on
text: it stays pure
(no file, process, clock or HTTP import), and each rule of the display conversion and the row extraction holds.

Run: uv run pytest -q src/limn/documents/tests/test_outline.py
"""

import ast
import unittest
from pathlib import Path

from limn.documents import outline
from limn.documents.outline import tex_group, tex_plain, toc_labels

from helpers_cpu import within_cpu

OUTLINE_PY = Path(outline.__file__)
PURE_IMPORTS = {"__future__", "re", "typing", "unicodedata"}


def toc(level: str, body: str, page: str = "1", anchor: str | None = "a.1") -> str:
    """One .aux line as LaTeX writes it for a table-of-contents entry (anchor None: the 3-argument form without
    hyperref)."""
    tail = "" if anchor is None else "{%s}" % anchor
    return "\\@writefile{toc}{\\contentsline {%s}{%s}{%s}%s}\n" % (level, body, page, tail)


class Purity(unittest.TestCase):
    """The parser is a decision over text; reading the file is the caller's (R1)."""

    def test_imports_only_pure_standard_modules(self):
        """A file, process, clock or HTTP import would put an effect inside the parser."""
        tree = ast.parse(OUTLINE_PY.read_text(encoding="utf-8"))
        modules = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        modules |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertLessEqual(modules, PURE_IMPORTS)


class TexGroup(unittest.TestCase):
    """tex_group finds one balanced brace group."""

    def test_returns_content_and_end_after_leading_space(self):
        """Whitespace before the brace is skipped; the end index is just past the closing brace."""
        self.assertEqual(tex_group("  {a{b}c}rest", 0), ("a{b}c", 9))

    def test_escaped_braces_do_not_count(self):
        """\\{ and \\} inside a group are text, not nesting."""
        self.assertEqual(tex_group(r"{a\}b}x", 0), (r"a\}b", 6))

    def test_none_without_an_opening_brace_or_when_unclosed(self):
        """No group starts at pos, or it never closes: None."""
        self.assertIsNone(tex_group("x{a}", 0))
        self.assertIsNone(tex_group("{a{b}", 0))
        self.assertIsNone(tex_group("   ", 0))


class TexPlain(unittest.TestCase):
    """tex_plain converts a title for display, or refuses with ValueError."""

    def test_text_macros_are_unwrapped_and_specials_kept(self):
        """Wrappers keep their content; escaped specials keep the character; groups flatten."""
        self.assertEqual(tex_plain(r"A \textbf{nested {title}} \& B \emph{x}\_y"), "A nested title & B x_y")

    def test_texorpdfstring_takes_the_pdf_side(self):
        """The first argument (TeX) is dropped, the second (PDF string) shown."""
        self.assertEqual(tex_plain(r"Use \texorpdfstring{$x^2$}{x squared}"), "Use x squared")

    def test_spacing_ties_and_dashes(self):
        """Spacing macros and ~ become spaces, whitespace collapses, --- and -- become dashes."""
        self.assertEqual(tex_plain(r"a\quad b~c \,d  e---f--g"), "a b c d e—f–g")

    def test_ignored_macros_vanish(self):
        """\\protect, \\relax and \\ignorespaces leave nothing."""
        self.assertEqual(tex_plain(r"\protect\relax Title\ignorespaces"), "Title")

    def test_names_accents_and_text_symbols_are_written_out(self):
        """The names of TeX, the text symbols, letters and accents a heading holds read as the page prints them. A macro
        of letters takes the spaces after it, as TeX does; one that only sets the entry's form leaves nothing."""
        for source, shown in (
            (r"Fontes com Xe\LaTeX  ", "Fontes com XeLaTeX"),
            (r"abn\TeX  2 and \LaTeXe {}", "abnTeX2 and LaTeX2ε"),
            (r"Appendix\nobreakspace  {}A: Proof", "Appendix A: Proof"),
            (r"Without \textbackslash include\textbar  x", "Without \\include|x"),
            (r"The begin\dots  {} end \textendash  {} \textemdash  {}", "The begin… end – —"),
            (r"\nonumberline List of Tables\xspace  ", "List of Tables"),
            (
                r"\"Uberblick, \'Indice, l\'{\i }neas, \c {c}, Refer\^encias",
                "Überblick, Índice, líneas, ç, Referências",
            ),
            (r"Stra\ss e, \O  re, \v {S}koda, \~nandu", "Straße, Øre, Škoda, ñandu"),
        ):
            with self.subTest(source=source):
                self.assertEqual(tex_plain(source), shown)

    def test_the_numbers_and_spaces_of_chinese_and_japanese_classes_are_read(self):
        """ctex ends a chapter's number with a space of a length and Japanese classes set one between a number and its
        title: a space of a length is a space, one that draws back and a kern are none. A section sign, digits set
        upright in a vertical line and the mark before an opening bracket read as the page prints them."""
        for source, shown in (
            (r"第一章\hspace  {.3em}", "第一章"),
            (r"声\hspace  {1em}明 a\hspace *{2pt}b", "声 明 a b"),
            (r"（1）\hspace  {-1em}x", "（1）x"),
            (r"\hskip 1\zw {はじめに}", "はじめに"),
            (r"摘\hskip 1em plus .5em minus 1fil\relax 要 a\hskip -2pt b", "摘 要 ab"),
            (r"p\kern -.10em\TeX  系列", "pTeX系列"),
            (r"\S  2.4", "§2.4"),
            (r"$\S  $\,3.1", "§ 3.1"),
            (r"第\rensuji  {1}章", "第1章"),
            (r"規則\<（参考）", "規則（参考）"),
        ):
            with self.subTest(source=source):
                self.assertEqual(tex_plain(source), shown)

    def test_an_accent_without_its_letter_is_refused(self):
        """An accent at the end of the text, over a group of more than a letter or over a macro has no letter to write."""
        for text in (r"a\'", r"\'{ab}", r"\'\alpha"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                tex_plain(text)

    def test_refuses_what_it_cannot_display(self):
        """Math, an unknown macro, a stray brace, a wrapper without its group, a space without its length, over-deep or
        over-long text."""
        for text in (
            "$x$",
            r"\hspace",
            r"\hskip a",
            r"\kern\wd0",
            r"\alpha",
            "a}",
            r"\textbf",
            r"\texorpdfstring{a}",
            "{" * 14 + "}" * 14,
            "x" * 4001,
        ):
            with self.subTest(text=text[:20]), self.assertRaises(ValueError):
                tex_plain(text)


class TocLabels(unittest.TestCase):
    """toc_labels extracts one row per sectioning entry, in file order."""

    def test_numbered_and_unnumbered_entries(self):
        """\\numberline gives the number; without it the number is empty. The anchor is the fourth argument."""
        aux = toc("section", r"\numberline {2}Intro", "iv", "section.2") + toc("section", "Preface", "i", "section*.1")
        self.assertEqual(
            toc_labels(aux),
            [
                {"number": "2", "title": "Intro", "page": "iv", "level": "section", "anchor": "section.2"},
                {"number": "", "title": "Preface", "page": "i", "level": "section", "anchor": "section*.1"},
            ],
        )

    def test_protected_numberline_and_three_argument_form(self):
        """\\protect\\numberline counts as a number; without hyperref there is no anchor."""
        self.assertEqual(
            toc_labels(toc("subsection", r"\protect \numberline {1.1}Next", "3", None)),
            [{"number": "1.1", "title": "Next", "page": "3", "level": "subsection", "anchor": ""}],
        )

    def test_the_numbers_of_koma_memoir_and_ams_classes_are_read(self):
        """memoir's \\chapternumberline and \\partnumberline and the AMS classes' \\tocsection {name}{number}{title}
        say the number as \\numberline does; the AMS name (Appendix) is no part of the number."""
        aux = (
            toc("chapter", r"\chapternumberline {2}Methods")
            + toc("part", r"\partnumberline {I}Theory")
            + toc("section", r"\tocsection {}{3}{Results}")
            + toc("section", r"\tocsection {Appendix}{A}{Proofs}")
            + toc("subsection", r"\tocsubsection {}{}{Thanks}")
        )
        self.assertEqual(
            [(row["number"], row["title"]) for row in toc_labels(aux)],
            [("2", "Methods"), ("I", "Theory"), ("3", "Results"), ("A", "Proofs"), ("", "Thanks")],
        )

    def test_a_line_after_the_language_of_older_babel_is_read(self):
        """babel before 3.9 writes the language of each line in front of it: the line is a heading all the same."""
        line = toc("chapter", r"\numberline {1}Bevezet").replace(
            "\\contentsline", r"\select@language{hungarian} \contentsline"
        )
        self.assertEqual([(row["number"], row["title"]) for row in toc_labels(line)], [("1", "Bevezet")])

    def test_other_lists_levels_and_malformed_lines_are_skipped(self):
        """A list of figures, a non-sectioning level, a line without \\contentsline, too few groups, and a
        \\numberline without its group give no row."""
        aux = (
            "\\@writefile{lof}{\\contentsline {figure}{\\numberline {1}F}{2}{figure.1}}\n"
            + toc("figure", r"\numberline {1}F")
            + "\\@writefile{toc}{\\relax }\n"
            + "\\@writefile{toc}{\\contentsline {section}{Only two}}\n"
            + toc("section", r"\numberline Bad")
            + toc("section", r"\tocsection {}{1}Bad")
            + "\\@writefile{toc}{unclosed\n"
        )
        self.assertEqual(toc_labels(aux), [])

    def test_unconvertible_title_keeps_a_placeholder_row(self):
        """The row stays (so later rows keep their positions) with no number or title and the raw page cut to 40."""
        page = "p" * 50
        rows = toc_labels(
            toc("section", r"\numberline {3}$E=mc^2$", page, "s.3") + toc("section", r"\numberline {4}Next")
        )
        self.assertEqual(rows[0], {"number": "", "title": "", "page": "p" * 40, "level": "section", "anchor": "s.3"})
        self.assertEqual(rows[1]["number"], "4")

    def test_a_chapter_of_a_chinese_book_keeps_its_number(self):
        """ctex writes a space of a length after the number of every chapter."""
        rows = toc_labels(toc("chapter", r"\numberline {第一章\hspace  {.3em}}绪论", "1", "chapter.1"))
        self.assertEqual([(row["number"], row["title"]) for row in rows], [("第一章", "绪论")])

    def test_every_heading_the_viewer_lists_has_its_row(self):
        """The viewer lists the first 2,000 entries of a PDF's outline, and numbers an entry from its row here: the
        2,000th heading of a long document has its row, as the first has."""
        aux = "".join(toc("section", r"\numberline {%d}Heading %d" % (n, n)) for n in range(1, 2001))
        rows = toc_labels(aux)
        self.assertEqual([row["number"] for row in rows], [str(n) for n in range(1, 2001)])

    def test_anchor_is_cut_and_rows_are_capped(self):
        """An anchor keeps 200 characters; no more rows are read than the viewer lists."""
        self.assertEqual(len(toc_labels(toc("section", "T", "1", "x" * 300))[0]["anchor"]), 200)
        self.assertEqual(len(toc_labels(toc("section", "T") * 2050)), 2000)

    def test_groups_that_never_close_or_stand_in_each_other_cost_one_pass(self):
        """A file may hold any number of them: the text is read once, not once from each to its end. The lines after
        one that was cut short are still read."""
        write = "\\@writefile{toc}{"
        for aux in (write * 4000, write * 4000 + "}" * 4000):
            with self.subTest(closed=aux.endswith("}")), within_cpu(1):
                self.assertEqual(toc_labels(aux), [])
        rows = toc_labels(write + "\\contentsline {section}{Cut\n" + toc("section", r"\numberline {2}Whole \{ one"))
        self.assertEqual([(row["number"], row["title"]) for row in rows], [("2", "Whole { one")])

    def test_empty_source_has_no_rows(self):
        """Nothing written, nothing shown."""
        self.assertEqual(toc_labels(""), [])


if __name__ == "__main__":
    unittest.main()
