"""A pick on a build whose source was edited since answers where the dragged text stands now
(docs/handbook/domain.md §역변환이 두 경로인 이유, docs/handbook/build-sync.md §빌드가 읽은 원고 줄).

SyncTeX of a build numbers the lines of the source that build read. The build keeps those lines (its source record), and
the pick carries SyncTeX's range over to the file as it is today before anything else uses it. The first class stubs
SyncTeX and pdftotext at the module's two subprocess functions and writes the record the way a build does; the second
runs a real build and asks over the pick's HTTP entry.

Run: uv run pytest -q src/limn/pins/location/tests/test_pick_built_source.py
"""

import dataclasses
import itertools
import json
import os
import subprocess
import xml.etree.ElementTree as ET
from unittest import mock

from limn.builds import built_source, document_store, hold_store, page_folder_store
from limn.builds.values import BuildOk
from limn.pins.location import (
    http as location_http,
    input as location_input,
    resolve as pick_resolve,
    source as pick_source,
)

from helpers import TEX, Base, minimal_pdf, needs_tex, pick, ps, req, split_resp

BODY = ["Body line seven betaunique.", "Body line eight gammaunique."]  # lines 8-9 of TEX
ADDED = "\\section{Intro}\nAdded one.\n\nAdded two.\nAdded three.\n\n"  # five lines more than the heading alone
STALE = location_http.PICK_WARNINGS["stale"]
# Paragraphs whose last printed line holds one word, and what ended each: a blank line, an \item, a formula.
ONE_WORD_ENDS = r"""\documentclass{article}
\begin{document}
The pump of the first plant stays\\
in.

A rare name closes\\
quagga.

\begin{itemize}
\item The third pump rests\\
on.
\item The fourth pump runs.
\end{itemize}
Before a formula\\
at
\begin{equation}
a = b
\end{equation}
\end{document}
"""
# A list whose first item is one printed line and whose second is many: the points of a box over both miss the first.
SHORT_THEN_LONG = "\n".join(
    (
        "\\documentclass{article}",
        "\\begin{document}",
        "Some text before the list.",
        "\\begin{itemize}",
        "\\item Unheated rooms stay shut.",
        "\\item The second pump runs through the winter and feeds the floor of every room in turn,",
        *[
            "while the warm water of loop %d returns to the tank and the meter reads what it gave," % k
            for k in range(12)
        ],
        "and stops in spring.",
        "\\end{itemize}",
        "Some text after the list.",
        "\\end{document}",
        "",
    )
)
# A page of two columns whose paragraphs stand far apart in the source.
APART = "\n".join(
    (
        "\\documentclass[twocolumn]{article}",
        "\\begin{document}",
        "Leftmost words open the first column of this page.",
        "",
        "The heated floor of the north wing is old, and nobody walks on it before noon.",
        *["% a note to the authors"] * 40,
        "\\newpage",
        "Rightmost words open the second column of this page.",
        "\\end{document}",
        "",
    )
)
# Environments whose last paragraph or item ends in a printed line of one word, after others that the word is not in.
ONE_WORD_BEFORE_END = r"""\documentclass{article}
\newtheorem{lemma}{Lemma}
\begin{document}
\begin{lemma}
Warm air rises over the floor.

The second pump stays\\
evening.
\end{lemma}
Some text between.

\begin{enumerate}
\item The third pump rests.
\item The fourth pump runs until the\\
weekend.
\end{enumerate}
Some text between.

\begin{verbatim}
first = moment

second = moment
\end{verbatim}
\end{document}
"""

FORMULA_ROWS = r"""    a_1 &= b_1 + c_1 \\
    a_2 &= b_2 + c_2 + d_2"""

# A page whose last block is a formula of main.tex, put out by a line of the chapter read after it: SyncTeX names the
# white space between the formula and its number by that line of the other file.
FORMULA_THEN_CHAPTER = r"""\documentclass{article}
\usepackage{amsmath}
\begin{document}
\vspace*{%s}
AboveText rises over the formula.
\begin{equation}
  \begin{aligned}
%s
  \end{aligned}
\end{equation}
BelowText falls under the formula.

\input{chapter}
\end{document}
"""
# The same page with the rows in an align, lines 6-9: SyncTeX names its letters by the formula, and only the white space
# from a letter to its number by the chapter.
ALIGN_THEN_CHAPTER = FORMULA_THEN_CHAPTER.replace(
    "{equation}\n  \\begin{aligned}\n%s\n  \\end{aligned}\n\\end{equation}", "{align}\n%s\n\\end{align}"
)
NEXT_FORMULA = "\\begin{equation}\n  E = m c^2\n\\end{equation}\nThe chapter goes on.\n"


def formula_box(words, pad):
    """The box around the formula of FORMULA_THEN_CHAPTER (words: its page's), from its first letter to its number, with
    pad points more above and below."""
    above, below = (next(w for w in words if w.text == t) for t in ("AboveText", "BelowText"))
    ink = [w for w in words if above.top + 2 < w.top < below.top - 1]
    top, bottom = max(above.bottom, min(w.top for w in ink)), min(below.top, max(w.bottom for w in ink))
    return min(w.left for w in ink), top - pad, max(w.right for w in ink), bottom + pad


class PickAfterAnEdit(Base):
    """The fixture's document with a build on screen that read TEX, and a manuscript edited since."""

    def setUp(self):
        """The page folder of the build on screen, older than the manuscript by a minute."""
        super().setUp()
        self.D = ps.APP.docs[0]
        self.pages = self.D.dir / "pages"
        self.pages.mkdir(parents=True, exist_ok=True)
        (self.D.dir / "built_src_mtime.txt").write_text("%f" % (self.main.stat().st_mtime - 60), encoding="utf-8")

    def keep_built_source(self, text=TEX):
        """The build on screen kept main.tex as text, the way a LaTeX build publishes its source record."""
        record = built_source.encode({"main.tex": built_source.text_lines(text.encode("utf-8"))})
        (self.pages / built_source.SOURCE_NAME).write_text(record, encoding="utf-8")

    def edit(self, old, new):
        """Replace old by new in the manuscript, once, leaving it newer than the build."""
        text = self.main.read_text(encoding="utf-8")
        self.assertIn(old, text)
        self.main.write_text(text.replace(old, new, 1), encoding="utf-8")

    def pick(self, lo, hi, text="", named=(), blank=None, words=None, turned=None, inked=(), file="main.tex"):
        """pick for a box on page 1 of the build on screen, SyncTeX answering lines lo..hi of the build copy's main.tex
        and pdftotext printing text ("" - a region whose words decide nothing, so SyncTeX's range is the answer). named
        is the (file, line) SyncTeX answers at each of the box's points, 1 pt apart from (10, 20) to the right, its first
        the answer at a word's middle too, and blank its line in main.tex for a blank place. words are the words printed on the page, or a function that reads them;
        by default one covers the box. turned is how the page is shown turned, which moves the points as by_synctex
        moves them. inked are the boxes SyncTeX prints for every line, as (page, x, y, w, h). The range and the blank
        place are of file where that is not main.tex."""
        request = location_input.PickRequest(self.pages, 1, (10.0, 20.0, 150.0, 60.0), (600.0, 800.0), None)

        def by_synctex(pdf, page, x0, y0, x1, y1, turned, answers):
            """SyncTeX's range, and its answers point by point where the caller keeps them."""
            x0, y0, *_ = turned.source_rect(x0, y0, x1, y1) if turned else (x0, y0)
            for k, (name, line) in enumerate(named):
                answers[x0 + k, y0] = (str(self.D.build / name), line)
            return str(self.D.build / file), lo, hi

        def synctex_edit(pdf, page, x, y):
            """SyncTeX's answer at the page's corner, or at the middle of a word."""
            name, line = (file, blank) if (x, y) == (0, 0) or not named else named[0]
            return line and (str(self.D.build / name), line)

        everywhere = [pick_source.PageWord(0, 0, 600, 80, "")]
        printed = words if callable(words) else lambda pdf, page, turned: words or everywhere
        with (
            mock.patch.object(pick_source, "by_synctex", side_effect=by_synctex),
            mock.patch.object(pick_source, "synctex_edit", side_effect=synctex_edit),
            mock.patch.object(pick_source, "synctex_view", return_value=list(inked)),
            mock.patch.object(pick_source, "region_text", return_value=text),
            mock.patch.object(pick_source, "rendered_turn", return_value=turned),
            mock.patch.object(pick_source.PageWordsCache, "read", side_effect=printed),
        ):
            return pick_resolve.pick(self.D, request, ps.APP.location_service.context())

    def lines_of(self, picked):
        """The raw lines of a traced answer, read from the manuscript as it is now."""
        now = self.main.read_text(encoding="utf-8").splitlines()
        return now[picked.traced.raw_lo - 1 : picked.traced.raw_hi]

    def test_lines_added_above_since_the_build_leave_the_answer_on_the_dragged_text(self):
        """Five lines added above the paragraph after the build: SyncTeX still says 8-9, the answer is 13-14, the same
        two lines, and it carries no stale sentence - a rebuild and a second pick would answer these lines."""
        self.keep_built_source()
        self.edit("\\section{Intro}\n", ADDED)
        got = self.pick(8, 9)
        self.assertIsInstance(got, pick_resolve.Picked)
        self.assertEqual((got.traced.via, got.traced.raw_lo, got.traced.raw_hi), ("synctex", 13, 14))
        self.assertEqual(self.lines_of(got), BODY)
        self.assertEqual(got.n_lines, len(TEX.splitlines()) + 5)
        self.assertIn("betaunique", got.snippet)
        self.assertEqual(location_http.pick_answer(got)["warn"], "")

    def test_lines_removed_above_since_the_build_leave_the_answer_on_the_dragged_text(self):
        """The first paragraph removed after the build: the answer moves up with its text."""
        self.keep_built_source()
        self.edit("First paragraph line one about rarewordalpha.\nFirst paragraph line two.\n\n", "")
        got = self.pick(8, 9, " ".join(BODY))
        self.assertIsInstance(got, pick_resolve.Picked)
        self.assertEqual((got.traced.via, got.traced.raw_lo, got.traced.raw_hi), ("synctex", 5, 6))
        self.assertEqual(self.lines_of(got), BODY)

    def test_the_answer_names_the_version_it_was_counted_in_and_the_run_keeps_its_lines(self):
        """src_mtime is the manuscript's as the pick read it - not the build's - and is the last field of the answer;
        the lines kept under it are the ones the numbers were counted in, after another edit too."""
        self.keep_built_source()
        self.edit("\\section{Intro}\n", ADDED)
        mtime, lines = self.main.stat().st_mtime, self.main.read_text(encoding="utf-8").splitlines()
        got = self.pick(8, 9)
        self.edit("\\section{Intro}\n", ADDED)
        os.utime(self.main, (mtime + 5, mtime + 5))
        self.assertEqual(got.src_mtime, mtime)
        answer = location_http.pick_answer(got)
        self.assertEqual((list(answer)[-1], answer["src_mtime"]), ("src_mtime", mtime))
        kept = ps.APP.location_service.context().counted.get(str(self.main), mtime)
        self.assertEqual(list(kept), lines)
        self.assertEqual(list(kept)[got.traced.raw_lo - 1 : got.traced.raw_hi], BODY)

    def test_an_unchanged_file_under_a_newer_manuscript_is_answered_without_the_stale_sentence(self):
        """The manuscript's clock is newer than the build and this file is as the build read it: the lines are the
        build's own, so nothing asks for a rebuild."""
        self.keep_built_source()
        got = self.pick(8, 9)
        self.assertEqual((got.traced.raw_lo, got.traced.raw_hi), (8, 9))
        self.assertEqual(location_http.pick_answer(got)["warn"], "")

    def test_a_line_rewritten_inside_the_range_keeps_the_stale_sentence(self):
        """One of the two dragged lines rewritten: the answer spans where the range stands, and still says the PDF is
        older than the manuscript - the text on screen is no longer the text in those lines."""
        self.keep_built_source()
        self.edit("\\section{Intro}\n", ADDED)
        self.edit(BODY[1], "Body line eight, reworded.")
        got = self.pick(8, 9)
        self.assertIsInstance(got, pick_resolve.Picked)
        self.assertEqual((got.traced.raw_lo, got.traced.raw_hi), (13, 13))
        self.assertEqual(self.lines_of(got), BODY[:1])
        self.assertEqual(location_http.pick_answer(got)["warn"], STALE)

    def test_a_box_that_prints_only_a_table_stays_on_it_after_lines_were_added_above(self):
        """SyncTeX names the table's \\end line for all the box prints and the paragraph below it for the box's edge: the
        answer is the table, where it stands now. A line it names in another file is none of this file's. With a point
        in the paragraph too, or with no points, the range's words decide, which leaves the paragraph."""
        self.keep_built_source()
        self.edit("\\section{Intro}\n", ADDED)
        for named in ([("main.tex", 15)], [("main.tex", 15), ("other.tex", 17)]):
            got = self.pick(15, 17, named=named)
            self.assertEqual(self.lines_of(got), ["\\end{tabular}"])
            self.assertEqual((got.traced.lo, got.traced.hi), (17, 21))
        for named in ([("main.tex", 15), ("main.tex", 17)], []):
            self.assertEqual(self.lines_of(self.pick(15, 17, named=named)), ["After table epsilonunique."])

    def test_the_white_space_beside_what_the_box_prints_says_nothing(self):
        """SyncTeX names the white space next to a table's last word by the paragraph below it: only the points level
        with the words the box holds, and between them, tell, so the box stays on the table. With a word printed there
        as well, the box prints the paragraph too."""
        self.keep_built_source()
        points = [("main.tex", 15)] * 3 + [("main.tex", 17)] * 5
        word = pick_source.PageWord(9.0, 18.0, 12.5, 28.0, "x")
        for other in (
            pick_source.PageWord(14.0, 30.0, 40.0, 40.0, "y"),
            pick_source.PageWord(151.0, 18.0, 170.0, 28.0, "z"),
        ):
            got = self.pick(15, 17, named=points, words=[word, other])
            self.assertEqual((got.traced.lo, got.traced.hi), (12, 16))
        beside = pick_source.PageWord(14.0, 18.0, 40.0, 28.0, "y")
        got = self.pick(15, 17, named=points, words=[word, beside])
        self.assertEqual(self.lines_of(got), ["After table epsilonunique."])

    def test_a_word_beside_the_table_is_told_by_the_lines_the_build_read(self):
        """The last word of a box, out of reach of its points, is asked for on its own. When SyncTeX names the table for
        it too, the box is on the table; when it names the paragraph, the box prints that as well. The line it names is
        read from the build's lines: in the manuscript as it stands now that number is the \\begin line of the table,
        which would say nothing."""
        self.keep_built_source()
        self.edit("\\section{Intro}\n", ADDED)
        words = [pick_source.PageWord(10.5, 18.0, 13.5, 28.0, "x"), pick_source.PageWord(130, 18.0, 140, 28.0, "y")]
        table = [("main.tex", 15)] * 3
        got = self.pick(15, 17, named=[("main.tex", 15), *table], words=words)
        self.assertEqual((got.traced.lo, got.traced.hi), (17, 21))
        got = self.pick(15, 17, named=[("main.tex", 17), *table], words=words)
        self.assertEqual(self.lines_of(got), ["After table epsilonunique."])

    def test_the_words_of_a_page_shown_turned_are_level_where_its_points_are(self):
        """On a page shown turned a quarter the points run down the page along a line of text: the box is on the table
        while a word of that line covers only the points SyncTeX names the table for, and not once the next word covers
        the rest."""
        self.keep_built_source()
        points = [("main.tex", 15)] * 3 + [("main.tex", 17)] * 5
        turned = pick_source.TurnedPage(pick_source.PageFrame(800.0, 600.0, 90))
        word, beside = pick_source.PageWord(135, 19, 155, 22.5, "x"), pick_source.PageWord(135, 24, 155, 50, "y")
        got = self.pick(15, 17, named=points, words=[word], turned=turned)
        self.assertEqual((got.traced.lo, got.traced.hi), (12, 16))
        got = self.pick(15, 17, named=points, words=[word, beside], turned=turned)
        self.assertEqual(self.lines_of(got), ["After table epsilonunique."])

    def test_the_blank_places_of_the_page_say_nothing(self):
        """SyncTeX names a page's blank places by the line that put the page out. When that is the paragraph below a
        table, a box around the table with points there stays on the table. When it is the table's own \\end line, that
        line does not say that the box is on the table."""
        self.keep_built_source()
        got = self.pick(15, 17, named=[("main.tex", 15), ("main.tex", 17)], blank=17)
        self.assertEqual((got.traced.lo, got.traced.hi), (12, 16))
        got = self.pick(15, 17, named=[("main.tex", 15)], blank=15)
        self.assertEqual(self.lines_of(got), ["After table epsilonunique."])

    def test_a_range_within_a_paragraph_starts_no_tool_more(self):
        """The page's words are read, and SyncTeX asked again, only for a box whose range in the build leaves the text of
        one paragraph: over a blank line, or a display or a table."""
        self.keep_built_source()
        asked: list[object] = []

        def words(*args):
            """pdftotext's run for the words of the page."""
            asked.append(args)
            return []

        self.pick(8, 9, named=[("main.tex", 9)], words=words)
        self.assertEqual(asked, [])
        self.pick(5, 9, named=[("main.tex", 9)], words=words)
        self.assertEqual(len(asked), 1)
        self.pick(9, 15, named=[("main.tex", 9)], words=words)
        self.assertEqual(len(asked), 2)

    def test_a_range_over_two_paragraphs_is_answered_by_the_one_the_box_prints(self):
        """SyncTeX named the box's white space by the paragraph above, and the word it prints by its own: the pick asks
        for the lines of what the box prints, and the answer leaves out the paragraph above."""
        self.keep_built_source()
        self.assertEqual(self.lines_of(self.pick(5, 8, named=[("main.tex", 8)])), BODY[:1])

    def test_a_file_saved_while_the_points_are_asked_is_weighed_as_saved(self):
        """What the box's points are on is asked before the file's lines are read, as its text is: a manuscript saved
        while pdftotext reads the page's words is weighed as saved."""
        phrase = "zygomorphic quartzite lanterns"

        def saved(*_args):
            """pdftotext's run, during which the file is saved with one more line holding phrase."""
            self.main.write_text(self.main.read_text(encoding="utf-8") + phrase + "\n", encoding="utf-8")
            return []

        self.assertEqual(self.lines_of(self.pick(9, 15, phrase, words=saved)), [phrase])

    def test_the_lines_named_in_a_range_edited_since_the_build_say_nothing(self):
        """A line inside SyncTeX's range rewritten after the build: the range's lines are no longer the ones SyncTeX
        named, so the box is answered by its range alone, as when nothing says what it prints."""
        self.keep_built_source()
        self.edit("\\section{Intro}\n", ADDED)
        points = [("main.tex", 15)]
        self.assertEqual(
            self.lines_of(self.pick(9, 15, named=points)), ["\\begin{tabular}{l}", "cell deltaunique \\\\"]
        )
        self.edit("% 꼬리 주석", "% another note\n% and one more")
        self.assertEqual(self.pick(9, 15, named=points).traced, self.pick(9, 15).traced)

    def test_text_deleted_since_the_build_is_refused_not_answered_at_its_old_numbers(self):
        """The dragged paragraph deleted after the build: lines 8-9 now hold other text, and the answer is the
        refusal - with the region's words too, which are in no line any more."""
        self.keep_built_source()
        self.edit("\n".join(BODY) + "\n", "")
        self.assertEqual(self.pick(8, 9), pick_resolve.NoSourceHere())
        self.assertEqual(self.pick(8, 9, " ".join(BODY)), pick_resolve.NoSourceHere())
        self.assertEqual(
            location_http.pick_answer(self.pick(8, 9))["reason"],
            "no_source_here",
        )

    def test_text_moved_out_of_reach_of_the_diff_is_found_by_its_words(self):
        """The paragraph cut and pasted to the end of the document: the line diff no longer pairs it, so SyncTeX has
        no range, and the region's words find it where it stands - with the stale sentence, as the text path alone
        answered."""
        self.keep_built_source()
        self.edit("\n".join(BODY) + "\n", "")
        self.edit("Tail paragraph zetaunique.\n", "Tail paragraph zetaunique.\n\n" + "\n".join(BODY) + "\n")
        got = self.pick(8, 9, " ".join(BODY))
        self.assertIsInstance(got, pick_resolve.Picked)
        self.assertEqual(got.traced.via, "text")
        self.assertEqual(self.lines_of(got), BODY)
        self.assertEqual(location_http.pick_answer(got)["warn"], STALE)

    def test_a_build_without_the_record_is_answered_with_synctex_s_numbers_and_the_stale_sentence(self):
        """A build made before builds kept their source: the answer is SyncTeX's lines as they are, and the stale
        sentence says they may be off. Lines 9-10 are both text in today's file, so no end of the range is a line that
        closed a paragraph (drag_edges.drop_closing_lines) and the numbers come back untouched."""
        self.edit("\\section{Intro}\n", ADDED)
        got = self.pick(9, 10)
        self.assertIsInstance(got, pick_resolve.Picked)
        self.assertEqual((got.traced.via, got.traced.raw_lo, got.traced.raw_hi), ("synctex", 9, 10))
        self.assertEqual(location_http.pick_answer(got)["warn"], STALE)

    def test_a_record_that_does_not_hold_the_file_or_cannot_be_read_counts_as_none(self):
        """A record of another file, a damaged record and a record that is a link to one: each is no record, so
        SyncTeX's numbers stand as they are."""
        self.edit("\\section{Intro}\n", ADDED)
        record = self.pages / built_source.SOURCE_NAME
        elsewhere = self.pages / "elsewhere.json"
        elsewhere.write_text(built_source.encode({"main.tex": TEX.splitlines()}), encoding="utf-8")
        for make in (
            lambda: record.write_text(built_source.encode({"other.tex": TEX.splitlines()}), encoding="utf-8"),
            lambda: record.write_text('{"format": 1, "files": {"main.tex": ', encoding="utf-8"),
            lambda: record.write_text('{"format": 1, "files": {"main.tex": [1, 2]}}', encoding="utf-8"),
            lambda: os.symlink(elsewhere, record),
        ):
            record.unlink(missing_ok=True)
            make()
            got = self.pick(9, 10)  # both lines text in today's file, as in the test above
            self.assertEqual((got.traced.raw_lo, got.traced.raw_hi), (9, 10))

    def test_a_word_the_next_formula_may_not_have_printed_is_a_zero_match(self):
        """SyncTeX names a word alone in its row by the formula that put the page out, sets a box of that formula where the
        word is, as LuaTeX's does, and names a point of another file too. That formula is the answer, as a 0% match with
        the warning: that it writes the same word tells nothing."""
        formula = "\\begin{document}\nAbove.\n\n\\begin{equation}\n  Pump\n\\end{equation}\n"
        self.main.write_text(formula, encoding="utf-8")
        word, here = pick_source.PageWord(20.0, 30.0, 46.0, 40.0, "Pump"), [(1, 15.0, 31.5, 90.0, 7.0)]
        for points, score in ((["main.tex", "main.tex", "other.tex"], 0.0), (["main.tex", "main.tex"], 1.0)):
            with self.subTest(points=points):
                named = [(name, 6) for name in points]
                got = self.pick(6, 6, text="Pump", named=named, blank=6, words=[word], inked=here)
                self.assertEqual((got.traced.raw_lo, got.traced.raw_hi, got.traced.score), (5, 5, score))
                self.assertEqual("(0%)" in location_http.pick_answer(got)["warn"], score == 0.0)

    def test_a_box_nothing_names_a_line_of_is_answered_by_its_words_alone(self):
        """The points and the words of the box name only the line that put the page out, which prints nothing there: the
        line that writes the words is the answer, and where none does the drag is refused."""
        named = [("main.tex", 11), ("main.tex", 11)]
        got = self.pick(11, 11, text=BODY[0], named=named, blank=11)
        self.assertEqual((got.traced.via, got.traced.raw_lo, got.traced.raw_hi), ("text", 8, 8))
        self.assertEqual(self.pick(11, 11, text="x", named=named, blank=11), pick_resolve.NoSourceHere())

    def test_a_file_named_for_the_blank_alone_does_not_answer_by_its_words(self):
        """Every point and every word of the box names a line of another file that prints nothing there. That it writes
        the words of the drag, which no line of main.tex does, makes it no answer."""
        words = "zygomorphic quartzite lanterns"
        (self.src / "chapter.tex").write_text(f"First.\n\n{words}\n", encoding="utf-8")
        self.edit("\\section{Intro}\n", "\\section{Intro}\n\\input{chapter}\n")
        named = [("chapter.tex", 3), ("chapter.tex", 3)]
        got = self.pick(3, 3, text=words, named=named, blank=3, file="chapter.tex")
        self.assertEqual(got, pick_resolve.NoSourceHere())


class BesideBlank(Base):
    """What beside_blank makes of SyncTeX's answers, for a box around one word of page 1 whose points name the line that
    put the page out: line 7 of chapter.tex."""

    BLANK = ("chapter.tex", 7)
    WORD = pick_source.PageWord(100.0, 100.0, 106.0, 110.0, "x")

    def told(self, points, printed=(), words=(WORD,), named=BLANK, beside=None):
        """beside_blank's answer where the box's points name points, one after another, and each word of the box names
        named, and BLANK's line prints the boxes printed (page, x, y, w, h). beside is what a word of the page right of
        the box, in the row of WORD, names, and its text."""

        def synctex_edit(pdf, page, x, y):
            """BLANK at the page's corner, beside right of the box, and named at the middle of a word of it."""
            return self.BLANK if (x, y) == (0, 0) else beside[0] if beside and x > 200.0 else named

        around = [*words, *([] if beside is None else [pick_source.PageWord(240.0, 101.0, 250.0, 109.0, beside[1])])]

        answers = {(float(at), 105.0): hit for at, hit in enumerate(points)}
        with (
            mock.patch.object(pick_source, "synctex_edit", side_effect=synctex_edit),
            mock.patch.object(pick_source, "synctex_view", return_value=list(printed)),
        ):
            return pick_source.beside_blank(
                self.src / "main.pdf", 1, (*self.BLANK, 7), answers, lambda: words, lambda: around, 842.0
            )

    def test_words_that_tell_nothing_give_no_line(self):
        """Nothing in the box names another line, and that line prints nothing there: on another page, without a width or
        a height, above the word, or only the body of the page or a column, which holds every line of it."""
        for printed in (
            (),
            ((2, 90.0, 95.0, 90.0, 20.0),),
            ((1, 90.0, 95.0, 0.0, 20.0),),
            ((1, 90.0, 40.0, 90.0, 20.0),),
            ((1, 72.0, 80.0, 467.0, 548.0), (1, 72.0, 80.0, 229.0, 548.0)),
        ):
            with self.subTest(printed=printed):
                self.assertEqual(self.told([self.BLANK, self.BLANK], printed), (None, True, self.BLANK))

    def test_one_word_does_not_tell_against_the_points_of_another_file(self):
        """The line prints where the word is and is all that is named for it, but a word alone is named by the blank
        before it as well: with a point that names another file the answer is not sure, and without one, or with a second
        word in the row, it is."""
        here, other = [(1, 90.0, 101.5, 90.0, 7.0)], ("main.tex", 4)
        beside = pick_source.PageWord(110.0, 100.0, 116.0, 110.0, "y")
        for points, words, sure in (
            ([self.BLANK, self.BLANK, other], (self.WORD,), False),
            ([self.BLANK, self.BLANK], (self.WORD,), True),
            ([self.BLANK, self.BLANK, other], (self.WORD, beside), True),
        ):
            with self.subTest(points=points, words=len(words)):
                self.assertEqual(self.told(points, here, words), ((*self.BLANK, 7), sure, None))

    def test_words_tell_who_printed_them_without_a_box(self):
        """A page of another PDF that the line put in leaves no box of its text. Two words of a row that all name the line
        tell that it printed them, and so does a longer word alone in its row. A letter or a number does with a longer word
        beside it that names the line too. A formula's number beside a letter names the formula, and a letter across the
        gutter may stand after a blank itself."""
        points, kept = [self.BLANK, self.BLANK], ((*self.BLANK, 7), True, None)
        second = pick_source.PageWord(110.0, 100.0, 116.0, 110.0, "y")
        self.assertEqual(self.told(points, words=(self.WORD, second)), kept)
        gone, formula = (None, True, self.BLANK), ("main.tex", 4)
        for text, beside, told in (
            ("Abstract", None, kept),
            ("12", None, gone),
            ("12", (self.BLANK, "34"), kept),
            ("x", (self.BLANK, "axis"), kept),
            ("x", (self.BLANK, "y"), gone),
            ("x", (formula, "(1)"), gone),
        ):
            with self.subTest(text=text, beside=beside):
                self.assertEqual(
                    self.told(points, words=(dataclasses.replace(self.WORD, text=text),), beside=beside), told
                )

    def test_a_word_a_little_above_or_below_the_line_s_box_is_in_it(self):
        """pdftotext's box of a word is taller than TeX's of its letters, so the middle of the one may be a point or so off
        the other: it is the word of another line only farther off."""
        for top, height, found in ((95.0, 8.5, True), (106.5, 7.0, True), (90.0, 12.0, False), (108.0, 7.0, False)):
            with self.subTest(top=top):
                told = self.told([self.BLANK, self.BLANK], [(1, 90.0, top, 90.0, height)])
                self.assertEqual(told[0], (*self.BLANK, 7) if found else None)

    def test_a_word_another_line_is_named_for_is_not_the_line_s_own(self):
        """A box that the line set may hold what another line prints, as a tall table's does: a row in it whose word names
        another line is that line's."""
        table, other = [(1, 72.0, 40.0, 467.0, 300.0)], ("main.tex", 4)
        for points in ([self.BLANK, self.BLANK, other], [self.BLANK, self.BLANK]):
            with self.subTest(points=points):
                self.assertEqual(self.told(points, table, named=other), ((*other, 4), True, self.BLANK))

    def test_a_box_that_one_point_or_no_word_tells_of_keeps_its_line(self):
        """A point drawn on the page, and a box on a picture, are answered as SyncTeX answers them, with nothing asked."""
        for points, words in (([self.BLANK], (self.WORD,)), ([self.BLANK, ("main.tex", 4)], ())):
            with self.subTest(points=points):
                self.assertEqual(self.told(points, words=words), ((*self.BLANK, 7), True, None))


class RealBuild(Base):
    """A real LaTeX build, picked against by name after the manuscript moved on."""

    def drag(self, build):
        """The pick request of a drag over the upper part of page 1 of build `build`."""
        page = page_folder_store.page_sizes(self.D.dir / build, ps.APP.C.dpi)[0]
        return {
            "page": 1,
            "x0": page["pt_w"] * 0.2,
            "y0": page["pt_h"] * 0.215,
            "x1": page["pt_w"] * 0.8,
            "y1": page["pt_h"] * 0.235,
            "pdf_build": build,
        }

    def raw_lines(self, answer):
        """The lines raw_lo..raw_hi of a pick answer, read from the manuscript as it is now."""
        now = self.main.read_text(encoding="utf-8").splitlines()
        return now[answer["raw_lo"] - 1 : answer["raw_hi"]]

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_a_pick_on_an_older_build_answers_the_text_that_was_dragged_after_edits_and_rebuilds(self):
        """Build, hold the build and ask where a drag lands; then add five lines above it, rebuild, add a comment
        line, rebuild again. The same drag on the first build answers the same text, five and then six lines lower,
        with no stale sentence. After the dragged lines are deleted it is refused or found elsewhere by its words -
        never answered at the numbers the first build knew."""
        self.D = ps.APP.docs[0]
        self.assertIsInstance(ps.APP.build_requests.build_all(self.D), BuildOk)
        first = document_store.cur_pages(self.D).name
        self.assertTrue((self.D.dir / first / built_source.SOURCE_NAME).is_file())
        hold_store.set_hold(self.D, first, 1.0, "agent")  # keeps the first build's folder through the two rebuilds
        before = pick(self.drag(first))
        dragged = self.raw_lines(before)
        # the drag is over the first paragraph's printed line
        self.assertTrue(any("rarewordalpha" in line for line in dragged), before)
        text = self.main.read_text(encoding="utf-8")
        self.main.write_text(text.replace("\\section{Intro}\n", ADDED, 1), encoding="utf-8")
        unbuilt = pick(self.drag(first))
        self.assertEqual(self.raw_lines(unbuilt), dragged, "edited and not rebuilt yet")
        self.assertEqual(unbuilt["raw_lo"], before["raw_lo"] + 5)
        self.assertEqual(unbuilt["warn"], "")
        self.assertIsInstance(ps.APP.build_requests.build_all(self.D, force=True), BuildOk)
        text = self.main.read_text(encoding="utf-8")
        self.main.write_text(text.replace("\\begin{document}\n", "\\begin{document}\n% a comment\n", 1), "utf-8")
        self.assertIsInstance(ps.APP.build_requests.build_all(self.D, force=True), BuildOk)
        self.assertTrue(page_folder_store.is_slimmed(self.D.dir / first))
        after = pick(self.drag(first))
        self.assertEqual(after["pdf_build"], first)
        self.assertEqual(self.raw_lines(after), dragged)
        self.assertEqual((after["raw_lo"], after["raw_hi"]), (before["raw_lo"] + 6, before["raw_hi"] + 6))
        self.assertEqual((after["lo"], after["hi"]), (before["lo"] + 6, before["hi"] + 6))
        self.assertEqual(after["warn"], "")
        text = self.main.read_text(encoding="utf-8")
        self.main.write_text(text.replace("\n".join(dragged) + "\n", "", 1), encoding="utf-8")
        gone = pick(self.drag(first))
        if "error" in gone:
            self.assertEqual(gone["reason"], "no_source_here")
        else:
            self.assertEqual(gone["via"], "text", gone)
            self.assertNotEqual((gone["raw_lo"], gone["raw_hi"]), (before["raw_lo"], before["raw_hi"]))

    def forget_the_source(self, build, text):
        """Make build one from before builds kept what they read, of a manuscript that is text and older than it: SyncTeX
        at the points of a box is then all there is to go by."""
        (build / built_source.SOURCE_NAME).unlink()
        self.main.write_text(text, encoding="utf-8")
        os.utime(self.main, (1, 1))

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_the_one_word_on_the_last_printed_line_of_a_paragraph_is_found(self):
        """SyncTeX names a word alone on the last printed line of its paragraph by the line that ended the paragraph: in
        ONE_WORD_ENDS a blank line, the next \\item or a formula's \\begin line. The answer is the line the word is
        written on, without a warning, also when the file was edited since the build."""
        self.D = ps.APP.docs[0]
        self.main.write_text(ONE_WORD_ENDS, encoding="utf-8")
        self.assertIsInstance(ps.APP.build_requests.build_all(self.D), BuildOk)
        build = document_store.cur_pages(self.D)
        printed = pick_source.PageWordsCache().read(build / self.D.pdf_name, 1, None)
        for added in ("", "% added\n"):
            self.main.write_text(added + ONE_WORD_ENDS, encoding="utf-8")
            for word in ("in.", "quagga.", "on.", "at"):
                with self.subTest(word=word, added=added):
                    (at,) = [w for w in printed if w.text == word]
                    box = {"x0": at.left - 1, "y0": at.top - 1, "x1": at.right + 1, "y1": at.bottom + 1}
                    answer = pick({"page": 1, **box, "pdf_build": build.name})
                    self.assertNotIn("error", answer)
                    self.assertEqual((self.raw_lines(answer), answer["warn"]), ([word], ""))
        self.forget_the_source(build, ONE_WORD_ENDS)
        for word in ("in.", "quagga.", "on.", "at"):
            with self.subTest(word=word, record=False):
                (at,) = [w for w in printed if w.text == word]
                box = {"x0": at.left - 1, "y0": at.top - 1, "x1": at.right + 1, "y1": at.bottom + 1}
                self.assertEqual(self.raw_lines(pick({"page": 1, **box, "pdf_build": build.name})), [word])

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_a_box_over_two_items_holds_the_short_one_its_points_miss(self):
        """A box from the one printed line of an item to the end of the long item below it: every point SyncTeX is asked
        at is on the long one, and only the word the box begins on names the short one. The answer holds both, also when
        the file was edited since the build; a box around the long item alone is answered with that."""
        self.D = ps.APP.docs[0]
        self.main.write_text(SHORT_THEN_LONG, encoding="utf-8")
        self.assertIsInstance(ps.APP.build_requests.build_all(self.D), BuildOk)
        build = document_store.cur_pages(self.D)
        printed = pick_source.PageWordsCache().read(build / self.D.pdf_name, 1, None)
        short, long, end = (next(w for w in printed if w.text == text) for text in ("Unheated", "second", "spring."))
        right = max(w.right for w in printed if short.top <= w.top <= end.top)
        for added in (0, 1):
            self.main.write_text("% added\n" * added + SHORT_THEN_LONG, encoding="utf-8")
            for first, lines in ((short, (5, 19)), (long, (6, 19))):
                with self.subTest(first=first.text, added=added):
                    box = {"x0": short.left - 1, "y0": first.top + 1, "x1": right + 1, "y1": end.bottom + 1}
                    answer = pick({"page": 1, **box, "pdf_build": build.name})
                    self.assertNotIn("error", answer)
                    self.assertEqual((answer["lo"] - added, answer["hi"] - added), lines)

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_a_box_over_both_columns_names_the_one_left_out(self):
        """The first lines of the two columns of APART stand far apart in the source, and an answer is one range: a box
        over both warns with the first line of the column left out beside the answer's, also when the file was edited
        since the build. A box on one column warns of nothing."""
        self.D = ps.APP.docs[0]
        self.main.write_text(APART, encoding="utf-8")
        self.assertIsInstance(ps.APP.build_requests.build_all(self.D), BuildOk)
        build = document_store.cur_pages(self.D)
        printed = pick_source.PageWordsCache().read(build / self.D.pdf_name, 1, None)
        first, last = (next(w for w in printed if w.text == text) for text in ("Leftmost", "Rightmost"))
        lines = APART.splitlines()
        left, right = (next(k for k, line in enumerate(lines, 1) if line.startswith(w.text)) for w in (first, last))
        split = location_http.PICK_WARNINGS["split"]
        for added in (0, 1):
            self.main.write_text("% added\n" * added + APART, encoding="utf-8")
            here, there = left + added, right + added
            for word, warnings in ((first, {split % (here, there), split % (there, here)}), (last, {""})):
                with self.subTest(word=word.text, added=added):
                    box = {"x0": word.left - 1, "y0": word.top - 1, "x1": last.right + 1, "y1": word.bottom + 1}
                    answer = pick({"page": 1, **box, "pdf_build": build.name})
                    self.assertNotIn("error", answer)
                    self.assertIn(answer["warn"], warnings, (answer["lo"], answer["hi"]))
        self.forget_the_source(build, APART)
        box = {"x0": first.left - 1, "y0": first.top - 1, "x1": last.right + 1, "y1": first.bottom + 1}
        answer = pick({"page": 1, **box, "pdf_build": build.name})
        self.assertIn(answer["warn"], {split % (left, right), split % (right, left)})

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_the_one_word_before_an_end_line_is_answered_with_its_paragraph(self):
        """A word alone on the last printed line of a lemma or a list is named by SyncTeX for the \\end line below it:
        the answer is the paragraph or the item the word ends, not the whole environment. So is a line of a verbatim
        block, which TeX reads whole and names by its \\end line alone, where the same word ends another line of it."""
        self.D = ps.APP.docs[0]
        self.main.write_text(ONE_WORD_BEFORE_END, encoding="utf-8")
        self.assertIsInstance(ps.APP.build_requests.build_all(self.D), BuildOk)
        build = document_store.cur_pages(self.D)
        printed = pick_source.PageWordsCache().read(build / self.D.pdf_name, 1, None)
        for word, *each in (("evening.", (7, 8)), ("weekend.", (14, 15)), ("moment", (20, 20), (22, 22))):
            for at, lines in zip([w for w in printed if w.text == word], each, strict=True):
                with self.subTest(word=word, top=at.top):
                    box = {"x0": at.left - 1, "y0": at.top - 1, "x1": at.right + 1, "y1": at.bottom + 1}
                    answer = pick({"page": 1, **box, "pdf_build": build.name})
                    self.assertNotIn("error", answer)
                    self.assertEqual(((answer["lo"], answer["hi"]), answer["warn"]), (lines, ""))

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_a_pick_in_an_input_file_that_is_not_tex_follows_its_text_after_an_edit(self):
        """The document's body lies in parts/body.txt, read with \\input: SyncTeX answers lines of that file, and the
        build kept them although the file is no .tex. Five comment lines added at its top after the build: the same
        drag answers the same text five lines lower in body.txt, with no stale sentence - not the lines that moved
        into SyncTeX's numbers."""
        self.D = ps.APP.docs[0]
        head, body = TEX.split("\\begin{document}\n")
        body, tail = body.split("\\end{document}\n")
        parts = self.src / "parts"
        parts.mkdir()
        (parts / "body.txt").write_text(body, encoding="utf-8")
        self.main.write_text(
            head + "\\begin{document}\n\\input{parts/body.txt}\n\\end{document}\n" + tail, encoding="utf-8"
        )
        self.assertIsInstance(ps.APP.build_requests.build_all(self.D), BuildOk)
        first = document_store.cur_pages(self.D).name

        def dragged(answer):
            """The lines raw_lo..raw_hi of a pick answer, read from parts/body.txt as it is now."""
            now = (parts / "body.txt").read_text(encoding="utf-8").splitlines()
            return now[answer["raw_lo"] - 1 : answer["raw_hi"]]

        before = pick(self.drag(first))
        self.assertEqual((before["file"], before["via"]), (str(parts / "body.txt"), "synctex"), before)
        text = dragged(before)
        # the drag is over the first paragraph's printed line
        self.assertTrue(any("rarewordalpha" in line for line in text), before)
        (parts / "body.txt").write_text("".join("%% added %d\n" % i for i in range(5)) + body, encoding="utf-8")
        after = pick(self.drag(first))
        self.assertEqual((after["file"], after["via"]), (str(parts / "body.txt"), "synctex"), after)
        self.assertEqual(dragged(after), text)
        self.assertEqual((after["raw_lo"], after["raw_hi"]), (before["raw_lo"] + 5, before["raw_hi"] + 5))
        self.assertEqual(after["warn"], "")

    def chapter_after_a_formula(self, chapter, space, rows=FORMULA_ROWS, kept=True, document=FORMULA_THEN_CHAPTER):
        """Build document, whose formula of rows stands space down its page, with chapter as chapter.tex.
        Returns a function that picks a box of page 1 and that page's words, once SyncTeX names the page's blank places
        by the chapter (self.blank, the line), or by main.tex where document does not read one. Without kept the build has no record of the lines it read, as one made by
        an older Limn: its answer comes from what SyncTeX names at points of the box, not from the box's words."""
        self.D = ps.APP.docs[0]
        (self.src / "chapter.tex").write_text(chapter, encoding="utf-8")
        # the comment makes the second build of one formula a new one, which has a page record of its own
        self.main.write_text(document % (space, rows) + f"% kept: {kept}\n", encoding="utf-8")
        self.assertIsInstance(ps.APP.build_requests.build_all(self.D), BuildOk)
        pages = document_store.cur_pages(self.D)
        if not kept:
            (pages / built_source.SOURCE_NAME).unlink()
        pdf = ps.APP.assembly.builds.pins.publication(self.D, pages.name, ps.APP.C.state).pdf
        corner = pick_source.synctex_edit(pdf, 1, 0.0, 0.0)
        assert corner is not None
        put_out = "chapter.tex" if "\\input{chapter}" in document else "main.tex"
        self.assertEqual(corner[0].rsplit("/", 1)[-1], put_out, corner)
        self.blank = corner[1]

        def picked(x0, y0, x1, y1):
            """The answer to a drag over the box."""
            return pick({"page": 1, "x0": x0, "y0": y0, "x1": x1, "y1": y1, "pdf_build": pages.name})

        return picked, pick_source.PageWordsCache().read(pdf, 1, None)

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_a_box_around_a_formula_stays_in_its_file_when_another_file_put_the_page_out(self):
        """Most points of a box from the formula to its number are in white space that SyncTeX names by an equation of the
        chapter, on the next page: the answer is the formula of main.tex, not that equation, however far the box
        reaches into the space around it, and whether or not the build kept the lines it read."""
        chapter = "\\begin{equation}\n  E = m c^2\n\\end{equation}\nThe chapter goes on.\n"
        for kept in (True, False):
            picked, words = self.chapter_after_a_formula(chapter, "6.5in", kept=kept)
            above, below, number = (next(w for w in words if w.text == t) for t in ("AboveText", "BelowText", "(1)"))
            ink = [w for w in words if above.bottom <= w.top and w.bottom <= below.top]
            left, top, bottom = min(w.left for w in ink), min(w.top for w in ink), max(w.bottom for w in ink)
            for start, pad in ((left, 0.0), (left, 3.0), (left + 30.0, 1.0)):
                with self.subTest(start=start - left, pad=pad, kept=kept):
                    answer = picked(start, top - pad, number.right, bottom + pad)
                    self.assertEqual((answer["file"], answer["lo"], answer["hi"]), (str(self.main), 6, 11), answer)

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_a_formula_whose_rows_begin_with_a_bare_letter_stays_in_its_file(self):
        """SyncTeX names the first letter of such a row by the blank before it, the chapter's line, and only the rest of
        the row by the formula: the row is main.tex's all the same, whether or not the build kept the lines it read."""
        chapter = "\\begin{equation}\n  E = m c^2\n\\end{equation}\nThe chapter goes on.\n"
        starts = (("x &= y", "z &= w"), (r"\dot{Q} &= m c \Delta T", "W &= P t"))
        for (first, second), kept in itertools.product(starts, (True, False)):
            with self.subTest(first, kept=kept):
                rows = f"    {first} \\\\\n    {second}"
                picked, words = self.chapter_after_a_formula(chapter, "6.5in", rows, kept)
                above, below, number = (
                    next(w for w in words if w.text == t) for t in ("AboveText", "BelowText", "(1)")
                )
                ink = [w for w in words if above.top + 2 < w.top < below.top - 1]
                left, right = min(w.left for w in ink), number.right
                top, bottom = max(above.bottom, min(w.top for w in ink)), min(below.top, max(w.bottom for w in ink))
                answer = picked(left, top, right, bottom)
                self.assertEqual((answer["file"], answer["lo"], answer["hi"]), (str(self.main), 6, 11), answer)

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_a_box_on_the_display_that_put_the_page_out_stays_on_it(self):
        """The chapter opens with a display broken over the end of the page: SyncTeX names the page's blank places, and
        the words of the display too, by its last line. A box over its first rows and the last row of main.tex above
        them is answered with the display, which most of its points are on, by a build that did not keep the lines it
        read: only there do the points choose the file."""
        rows = " \\\\\n".join(f"  x_{{{n}}} &= y_{{{n}}} + z_{{{n}}}" for n in range(1, 31))
        chapter = f"\\allowdisplaybreaks\n\\begin{{align}}\n{rows}\n\\end{{align}}\n"
        picked, words = self.chapter_after_a_formula(chapter, "4.5in", kept=False)
        self.assertEqual(self.blank, 33)
        above, fourth = (next(w for w in words if w.text == t) for t in ("BelowText", "(4)"))
        answer = picked(above.left, above.top, fourth.right, fourth.bottom)
        self.assertEqual((answer["file"], answer["hi"]), (str(self.src / "chapter.tex"), 33), answer)

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_rows_of_one_letter_or_a_number_stay_in_their_file(self):
        """SyncTeX names the one letter of an `aligned` row by the blank before it, the chapter's line, and nothing else
        in the row says more: an item that is a number may be the page's. That line prints nothing on the page, so the
        answer is the formula."""
        for rows in ("    x \\\\\n    y", "    x &\\qquad 1 \\\\\n    y &\\qquad 2"):
            picked, words = self.chapter_after_a_formula(NEXT_FORMULA, "6.5in", rows, kept=False)
            for pad in (0.0, 3.0, 6.0):
                with self.subTest(rows=rows, pad=pad):
                    answer = picked(*formula_box(words, pad))
                    self.assertEqual((answer["file"], answer["lo"], answer["hi"]), (str(self.main), 6, 11), answer)

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_a_formula_in_a_column_stays_in_its_file(self):
        """On a page of two columns SyncTeX gives the line that put it out the bodies of the page and of each column, which
        hold the formula as they hold everything: that line prints none of it. What nothing but that line is named for
        is answered by nothing."""
        columns = (("{article}", "[twocolumn]{article}"), ("\\vspace*{%s}", "\\mbox{}\\newpage\\vspace*{%s}"))
        rows = "    x \\\\\n    y"
        for document, last in ((FORMULA_THEN_CHAPTER, 11), (ALIGN_THEN_CHAPTER, 9)):
            for narrow, wide in columns:
                document = document.replace(narrow, wide)
            picked, words = self.chapter_after_a_formula(
                "\\clearpage\n" + NEXT_FORMULA, "6.3in", rows, kept=False, document=document
            )
            for pad in (0.0, 3.0, 6.0):
                with self.subTest(last=last, pad=pad):
                    answer = picked(*formula_box(words, pad))
                    self.assertEqual(
                        (answer.get("file"), answer.get("lo"), answer.get("hi")), (str(self.main), 6, last)
                    )

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_a_page_of_another_pdf_stays_on_the_line_that_put_it_in(self):
        """The line that puts in a picture as tall as the page puts the page out as well. SyncTeX has no box of the words
        in the picture, and names that line for all of them and for every blank place."""
        (self.src / "sheet.pdf").write_bytes(minimal_pdf("Words of the sheet put in"))
        document = (
            "\\documentclass{article}\n\\usepackage{graphicx}\n\\begin{document}\n"
            "\\noindent\\includegraphics[height=.9\\textheight]{sheet.pdf}\\newpage\n%% %s %s\nAfter it.\n\\end{document}\n"
        )
        picked, words = self.chapter_after_a_formula("", "", "", kept=False, document=document)
        self.assertEqual(self.blank, 4)
        row = [w for w in words if words[0].top <= (w.top + w.bottom) / 2 <= words[0].bottom]
        self.assertGreater(len(row), 1, words)
        for held in (row[:1], row[-1:], row):
            with self.subTest(held=[w.text for w in held]):
                answer = picked(
                    *(min(w.left for w in held), min(w.top for w in held)),
                    *(max(w.right for w in held), max(w.bottom for w in held)),
                )
                self.assertEqual((answer.get("file"), answer.get("lo"), answer.get("hi")), (str(self.main), 4, 4))

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_a_box_whose_points_are_all_blank_asks_its_words(self):
        """Every point SyncTeX is asked at in a box a few points taller than an align is between its rows or right of its
        letters, and names the chapter alone: the letters themselves name the formula."""
        rows = "    x \\\\\n    y"
        picked, words = self.chapter_after_a_formula(
            NEXT_FORMULA, "6.5in", rows, kept=False, document=ALIGN_THEN_CHAPTER
        )
        for pad in (3.0, 4.0, 5.0, 6.0):
            with self.subTest(pad=pad):
                answer = picked(*formula_box(words, pad))
                self.assertEqual((answer["file"], answer["lo"], answer["hi"]), (str(self.main), 6, 9), answer)

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_the_next_formula_of_one_file_is_not_the_answer(self):
        """The line that put the page out is in the formula's own file where the manuscript is one file: the next formula,
        close below or farther off than the lines of one range may be."""
        rows = "    x \\\\\n    y"
        for apart in ("", "% a note\n" * 60):
            one_file = ALIGN_THEN_CHAPTER.replace("\\input{chapter}\n", apart.replace("%", "%%") + NEXT_FORMULA)
            picked, words = self.chapter_after_a_formula("", "6.5in", rows, kept=False, document=one_file)
            for pad in (3.0, 4.0, 5.0, 6.0):
                with self.subTest(notes=apart.count("\n"), pad=pad):
                    answer = picked(*formula_box(words, pad))
                    self.assertEqual((answer["file"], answer["lo"], answer["hi"]), (str(self.main), 6, 9), answer)

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_one_letter_rows_of_a_display_over_two_pages_stay_on_it(self):
        """The rows of a display broken over the end of the page are named by its last line, and so are the page's blank
        places. A row of one letter is no less printed by it: the answer is the display, without a warning."""
        rows = " \\\\\n".join(["  x"] * 30)
        chapter = f"\\allowdisplaybreaks\n\\begin{{align}}\n{rows}\n\\end{{align}}\n"
        picked, words = self.chapter_after_a_formula(chapter, "4.5in", kept=False)
        self.assertEqual(self.blank, 33)
        below = next(w for w in words if w.text == "BelowText")
        letters = sorted((w for w in words if w.text == "x" and w.top > below.bottom), key=lambda w: w.top)
        number = next(w for w in words if w.text == "(4)")
        for first, last, right in ((0, 2, number.right), (1, 1, number.right), (0, 2, letters[0].right)):
            with self.subTest(first=first, last=last, right=right):
                answer = picked(letters[0].left, letters[first].top, right, letters[last].bottom)
                self.assertEqual((answer["file"], answer["hi"]), (str(self.src / "chapter.tex"), 33), answer)
                self.assertEqual(answer["warn"], "", answer)

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_pick_marks_the_word_read_through_a_file_symlink(self):
        """The default range carries a box containing the printed word's centre on its page."""
        self.D = ps.APP.docs[0]
        body = self.src / "body.tex"
        body.write_text("Printed quokka phrase.\n", encoding="utf-8")
        (self.src / "alias.tex").symlink_to(body.name)
        self.main.write_text(
            "\\documentclass{article}\n\\begin{document}\n\\input{alias}\n\\end{document}\n", encoding="utf-8"
        )
        self.assertIsInstance(ps.APP.build_requests.build_all(self.D), BuildOk)
        self.assertEqual(self.marked_pages(1, "quokka"), {1})

    def marked_pages(self, number, phrase, filename="body.tex"):
        """Drag the printed word on the selected page and return all marks at its position."""
        pages = document_store.cur_pages(self.D)
        pdf = document_store.cur_pdf(self.D, pages)
        xml = subprocess.check_output(["pdftotext", "-bbox", str(pdf), "-"])
        page = ET.fromstring(xml).findall(".//{*}page")[number - 1]
        word = next(w for w in page.iterfind(".//{*}word") if w.text == phrase)
        x0, y0, x1, y1 = (float(word.attrib[k]) for k in ("xMin", "yMin", "xMax", "yMax"))
        answer = pick(dict(page=number, pdf_build=pages.name, x0=x0, y0=y0, x1=x1, y1=y1))
        self.assertEqual((answer["file"], answer["lo"], answer["hi"]), (str(self.src / filename), 1, 1))
        cx = (x0 + x1) / (2 * float(page.attrib["width"]))
        cy = (y0 + y1) / (2 * float(page.attrib["height"]))
        rung = next(r for r in answer["levels"] if r["level"] == answer["default_level"])
        return {b["page"] for b in rung.get("boxes", []) if self.contains(b["frac"], cx, cy)}

    @staticmethod
    def contains(frac, cx, cy):
        """The mark includes the centre of the selected word."""
        x, y, w, h = frac
        return x <= cx <= x + w and y <= cy <= y + h

    def build_repeated_input(self, target="body.tex", third=False):
        """Publish the alias and direct input on separate pages, optionally followed by an unrelated input."""
        self.D = ps.APP.docs[0]
        for name, phrase in (("body.tex", "quokka"), ("other.tex", "wombat")):
            (self.src / name).write_text(phrase + ". Done.\n", encoding="utf-8")
        (self.src / "alias.tex").symlink_to(target)
        self.main.write_text(
            "\\documentclass{article}\n\\begin{document}\n\\input{alias}\n\\newpage\n"
            "\\input{body}\n" + ("\\newpage\n\\input{other}\n" if third else "") + "\\end{document}\n",
            encoding="utf-8",
        )
        self.assertIsInstance(ps.APP.build_requests.build_all(self.D), BuildOk)

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_drag_on_second_occurrence_marks_both_inputs(self):
        """The second occurrence has its own mark even though the alias is listed first."""
        self.build_repeated_input()
        self.assertEqual(self.marked_pages(2, "quokka."), {1, 2})

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_retargeted_build_copy_link_keeps_publication_marks(self):
        """Repointing a build-copy link leaves a pick on the unrelated third page alone."""
        self.build_repeated_input(third=True)
        link = self.D.build / "alias.tex"
        link.unlink()
        link.symlink_to("other.tex")
        self.assertEqual(self.marked_pages(3, "wombat.", "other.tex"), {3})

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_case_only_target_spelling_marks_both_inputs(self):
        """Case-folding volumes recognize the same source under either spelling."""
        probe = self.src / "case-probe"
        probe.touch()
        if not (self.src / "CASE-PROBE").exists():
            self.skipTest("volume distinguishes filename case")
        self.build_repeated_input("BODY.tex")
        self.assertEqual(self.marked_pages(2, "quokka."), {1, 2})

    def snippet_pages(self, filename):
        """Pages covered by the published first line when read through the normal snippet route."""
        url = f"/api/snippet?file={filename}&lo=1&hi=1&levels=1&boxes=1"
        code, _, out = split_resp(self.talk(req("GET", url)))
        self.assertEqual(code, 200, out)
        return {box["page"] for rung in json.loads(out)["levels"] for box in rung.get("boxes", [])}

    def build_slash_inputs(self, inputs):
        """Publish the same source on successive pages through the exact input names given."""
        self.D = ps.APP.docs[0]
        (self.src / "sec").mkdir()
        (self.src / "sec/a.tex").write_text("Chapter text.\n")
        body = "\\newpage\n".join(f"\\input{{{name}}}\n" for name in inputs)
        self.main.write_text("\\documentclass{article}\n\\begin{document}\n" + body + "\\end{document}\n")
        self.assertIsInstance(ps.APP.build_requests.build_all(self.D), BuildOk)

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_double_slash_input_marks_both_spellings(self):
        """A repeated separator introduces a distinct SyncTeX tag on page one."""
        self.build_slash_inputs(["sec//a", "sec/a"])
        self.assertEqual(self.snippet_pages("sec/a.tex"), {1, 2})

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_double_slash_input_without_canonical_tag(self):
        """The only occurrence still prints under its literal double slash."""
        self.build_slash_inputs(["sec//a"])
        self.assertEqual(self.snippet_pages("sec/a.tex"), {1})

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_different_case_sensitive_file_has_no_mark(self):
        """An unpublished file with different case and identical bytes has no printed occurrence."""
        self.build_repeated_input()
        other = self.src / "BODY.tex"
        if other.exists():
            self.skipTest("volume folds filename case")
        other.write_bytes((self.src / "body.tex").read_bytes())
        self.assertEqual(self.snippet_pages("BODY.tex"), set())

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_dot_spelled_inputs_need_one_forward_call_per_range(self):
        """Forty ordinary inputs queried once each produce the same forty page marks as canonical lookup."""
        self.D = ps.APP.docs[0]
        chapters = [f"c{i}.tex" for i in range(40)]
        for name in chapters:
            (self.src / name).write_text("Chapter text.\n")
        body = "\\newpage\n".join(f"\\input{{./{name}}}\n" for name in chapters)
        self.main.write_text("\\documentclass{article}\n\\begin{document}\n" + body + "\\end{document}\n")
        self.assertIsInstance(ps.APP.build_requests.build_all(self.D), BuildOk)
        record = json.loads((document_store.cur_pages(self.D) / "source.json").read_text())
        for name in chapters:
            self.assertTrue(any("./" in literal for literal in record["inputs"][name]["names"]))
        with mock.patch.object(pick_source, "synctex_view", wraps=pick_source.synctex_view) as view:
            for page, name in enumerate(chapters, 1):
                self.assertEqual(self.snippet_pages(name), {page})
        self.assertEqual([c.args[1] for c in view.call_args_list], [str(self.D.build / name) for name in chapters])

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_ninth_input_keeps_canonical_page_instead_of_first_eight(self):
        """Once literal names overflow their limit, page nine is the canonical query's whole answer."""
        self.D = ps.APP.docs[0]
        (self.src / "body.tex").write_text("quokka. Done.\n")
        names = [f"alias{i}" for i in range(8)]
        for name in names:
            (self.src / f"{name}.tex").symlink_to("body.tex")
        body = "\\newpage\n".join(f"\\input{{{name}}}\n" for name in [*names, "body"])
        self.main.write_text("\\documentclass{article}\n\\begin{document}\n" + body + "\\end{document}\n")
        self.assertIsInstance(ps.APP.build_requests.build_all(self.D), BuildOk)
        self.assertEqual(self.marked_pages(9, "quokka."), {9})

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_renamed_file_does_not_inherit_a_published_mark(self):
        """Moving the printed source to an unpublished key must not move its snippet boxes with its inode."""
        self.build_repeated_input()
        source = self.src / "body.tex"
        renamed = self.src / "unprinted.tex"
        source.rename(renamed)
        source.write_bytes(renamed.read_bytes())
        self.assertEqual(self.snippet_pages("unprinted.tex"), set())

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_case_only_snippet_after_atomic_save_keeps_both_pages(self):
        """The unique published spelling survives a checkout inode change on a case-insensitive volume."""
        self.build_repeated_input()
        source = self.src / "body.tex"
        if not (self.src / "BODY.tex").exists():
            self.skipTest("volume distinguishes filename case")
        replacement = self.src / "saved"
        replacement.write_bytes(source.read_bytes())
        replacement.replace(source)
        self.assertEqual(self.snippet_pages("BODY.tex"), {1, 2})
