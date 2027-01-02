"""A drag on a bibliography entry answers the lines of its .bib entry (docs/handbook/domain.md §참고문헌 항목): through a
stubbed SyncTeX and page for every way an answer is refused, and with real TeX for the styles people use.

Run: uv run pytest -q src/limn/pins/location/tests/test_entry_pick.py
"""

import dataclasses
import json
import os
import subprocess
from unittest import mock

import pytest

from limn.builds import built_source, warm
from limn.builds.document_store import cur_pages
from limn.builds.values import BuildOk, BuildOkWithErrors
from limn.pins.location import (
    http as location_http,
    input as location_input,
    resolve as pick_resolve,
    source as pick_source,
)
from limn.pins.location.source import PageWord

from helpers import Base, needs_tex, ps

BIB = """@string{en = "Energy"}

@article{Kim2024,
  author = {Kim, Ada and Lee, Bora},
  title = {Thermal storage of {CO$_2$} "heat" pumps},
  journal = en,
  year = 2024,
}
@article{Kim2023,
  author = {Kim, Ada and Lee, Bora},
  title = {Optimal control of district cooling},
  journal = en,
  year = 2023,
}
"""
KIM2024 = (3, 8)
BIBTEX = r"""\begin{thebibliography}{1}
\bibitem{Kim2023}
Ada Kim and Bora Lee.
\newblock Optimal control of district cooling.
\newblock {\em Energy}, 2023.

\bibitem{Kim2024}
Ada Kim and Bora Lee.
\newblock Thermal storage of {CO$_2$} "heat" pumps.
\newblock {\em Energy}, 2024.

\end{thebibliography}
"""
BIBLATEX = r"""% $ biblatex auxiliary file $
\entry{Kim2024}{article}{}
  \name{author}{2}{}{{{hash=a1}{family={Kim},given={Ada}}}{{hash=b2}{family={Lee},given={Bora}}}}
  \field{title}{Thermal storage of {CO$_2$} "heat" pumps}
  \field{journaltitle}{Energy}
  \field{year}{2024}
\endentry
\entry{Kim2023}{article}{}
  \name{author}{2}{}{{{hash=a1}{family={Kim},given={Ada}}}{{hash=b2}{family={Lee},given={Bora}}}}
  \field{title}{Optimal control of district cooling}
  \field{journaltitle}{Energy}
  \field{year}{2023}
\endentry
"""
PAGE = (
    "References",
    "[1] Ada Kim and Bora Lee. Optimal control of district",
    "    cooling. Energy, 2023.",
    "[2] Ada Kim and Bora Lee. Thermal storage of CO2 “heat”",
    "    pumps. Energy, 2024.",
)
SIZE = (600.0, 800.0)


def page_words(rows=PAGE, top=100.0):
    """The words of rows as pdftotext gives them: 10 pt lines 12 pt apart, 6 pt a letter, four blanks an indent."""
    words = []
    for at, row in enumerate(rows):
        x = 50.0 + 6 * (len(row) - len(row.lstrip()))
        for word in row.split():
            words.append(PageWord(x, top + 12 * at, x + 6 * len(word) - 1, top + 12 * at + 10, word))
            x += 6 * (len(word) + 1)
    return tuple(words)


def rows_box(first, last, top=100.0):
    """The box around rows first..last of page_words."""
    return (48.0, top + 12 * first - 1, 500.0, top + 12 * last + 11)


class StubbedEntryPick(Base):
    """The fixture's document with a build that kept its .bbl and the names of the .bib files it read."""

    def setUp(self):
        """refs.bib beside main.tex, and the page folder of a build that read it."""
        super().setUp()
        self.D = ps.APP.docs[0]
        self.bib = self.src / "refs.bib"
        self.bib.write_text(BIB, encoding="utf-8")
        self.pages = self.D.dir / "pages"
        self.pages.mkdir(parents=True, exist_ok=True)
        self.publish(BIBTEX)

    def publish(self, bbl, reads=("main.tex", "refs.bib"), pages=None):
        """Leave bbl and the recipe that names the build's reads in the page folder."""
        pages = pages or self.pages
        (pages / "main.bbl").write_text(bbl, encoding="utf-8")
        made = warm.Reads(frozenset(reads), frozenset())
        recipe = warm.recipe(150, self.D.main.relative_to(self.src), [], made, "digest", [], "cold")
        (pages / warm.RECIPE_NAME).write_text(json.dumps(recipe), encoding="utf-8")

    def pick(self, box=None, synctex=None, words=None):
        """pick for a box on page 1, by default around [2], SyncTeX answering the build's own .bbl."""
        request = location_input.PickRequest(self.pages, 1, box or rows_box(3, 4), SIZE, None, (SIZE,))
        found = page_words() if words is None else words
        with (
            mock.patch.object(
                pick_source, "by_synctex", return_value=synctex or (str(self.D.build / "main.bbl"), 7, 7)
            ),
            mock.patch.object(pick_source.PageWordsCache, "read", return_value=found),
            mock.patch.object(pick_source, "region_text", return_value="Ada Kim and Bora Lee."),
        ):
            return pick_resolve.pick(self.D, request, ps.APP.location_service.context())

    def refused(self, **kwargs):
        """Assert that the pick answers what it did before entries were found."""
        self.assertEqual(self.pick(**kwargs), pick_resolve.GeneratedFile(".bbl"))

    def test_an_entry_answers_its_bib_lines_as_an_ordinary_pick(self):
        """The body is a line pick of refs.bib from `@article{` to the closing brace, one rung, no score and no boxes:
        the mark is the dragged rectangle."""
        body = location_http.pick_answer(self.pick())
        self.assertEqual((body["file"], body["via"]), (str(self.bib), "bib"))
        self.assertEqual((body["lo"], body["hi"], body["raw_lo"], body["raw_hi"]), (*KIM2024, *KIM2024))
        self.assertIsNone(body["score"])
        self.assertFalse(body["warn"])
        self.assertEqual([(rung["lo"], rung["hi"], "boxes" in rung) for rung in body["levels"]], [(*KIM2024, False)])
        self.assertIn("@article{Kim2024,", body["snippet"])

    def test_biblatex_answers_the_entry_instead_of_the_print_command(self):
        """SyncTeX names the \\printbibliography line there; a drag that is certain goes to the entry, and one over two
        entries keeps the command's line."""
        self.publish(BIBLATEX)
        self.main.write_text("Copper marmot spectra.\n\\printbibliography\n\\end{document}\n", encoding="utf-8")
        named = (str(self.D.build / "main.tex"), 2, 2)
        body = location_http.pick_answer(self.pick(synctex=named))
        self.assertEqual((body["file"], body["lo"], body["hi"], body["via"]), (str(self.bib), *KIM2024, "bib"))
        body = location_http.pick_answer(self.pick(box=rows_box(1, 4), synctex=named))
        self.assertEqual((body["file"], body["lo"], body["hi"]), (str(self.main), 2, 2))

    def test_a_drag_that_names_no_single_entry_is_refused_as_before(self):
        """Two entries, the heading alone, the heading with an entry, a line both entries hold, and white space."""
        for box in (rows_box(1, 4), rows_box(2, 3), rows_box(0, 0), rows_box(0, 2), (300.0, 500.0, 400.0, 520.0)):
            with self.subTest(box=box):
                self.refused(box=box)
        self.refused(words=page_words(("Ada Kim and Bora Lee. Energy.",)), box=rows_box(0, 0))

    def test_a_running_title_with_an_entrys_words_is_no_entry(self):
        """SyncTeX names the .bbl for a page header as well. One line of the words of an entry, away from that entry's
        other lines, is refused."""
        header = page_words(("Thermal storage",), top=20.0)
        self.refused(words=(*header, *page_words()), box=rows_box(0, 0, top=20.0))

    def test_the_key_follows_the_program_that_matched_it(self):
        """BibTeX takes kim2024 for Kim2024, biber does not."""
        self.publish(BIBTEX.replace("{Kim2024}", "{kim2024}"))
        self.assertIsInstance(self.pick(), pick_resolve.Picked)
        self.publish(BIBLATEX.replace("{Kim2024}", "{kim2024}"))
        self.refused()

    def test_a_bib_that_does_not_hold_the_key_once_is_refused(self):
        """Gone, there twice in one file, there in two files of the build, and in a file that is no text."""
        entry = "@article{Kim2024,\n}\n"
        for text in ("", BIB + entry):
            with self.subTest(text=text[-30:]):
                self.bib.write_text(text, encoding="utf-8")
                self.refused()
        self.bib.write_text(BIB, encoding="utf-8")
        (self.src / "more.bib").write_text(entry, encoding="utf-8")
        self.publish(BIBTEX, ("refs.bib", "more.bib"))
        self.refused()
        self.publish(BIBTEX)
        self.bib.write_bytes(BIB.encode("utf-16"))
        self.refused()

    def test_an_edited_bib_is_answered_where_the_key_is_now(self):
        """The lines are found by key in the file as it is now, so lines added above since the build do not shift the
        answer."""
        self.bib.write_text("% a note\n\n" + BIB, encoding="utf-8")
        body = location_http.pick_answer(self.pick())
        self.assertEqual((body["lo"], body["hi"]), (KIM2024[0] + 2, KIM2024[1] + 2))

    def test_only_bib_files_of_the_manuscript_that_the_build_read_are_opened(self):
        """A .bib the build did not name, one under a dot-named folder, one outside the manuscript, a link to one
        outside and one over the size limit are never answered."""
        outside = self.src.parent / "outside.bib"
        outside.write_text(BIB, encoding="utf-8")
        (self.src / ".private").mkdir()
        (self.src / ".private" / "refs.bib").write_text(BIB, encoding="utf-8")
        os.symlink(outside, self.src / "linked.bib")
        (self.src / "huge.bib").write_text(BIB + " " * (4 << 20), encoding="utf-8")
        for reads in ((), ("main.tex",), (".private/refs.bib",), ("../outside.bib",), ("linked.bib",), ("huge.bib",)):
            with self.subTest(reads=reads):
                self.publish(BIBTEX, reads)
                self.refused()

    def test_a_build_without_its_own_bbl_is_refused(self):
        """No .bbl (a build of an older Limn), a link in its place, one over the size limit, one with no entries, and
        a drag on another file's .bbl."""
        kept = self.pages / "main.bbl"
        self.refused(synctex=(str(self.D.build / "chapter1.bbl"), 7, 7))
        kept.write_text(BIBTEX + "%" * (4 << 20), encoding="utf-8")
        self.refused()
        kept.write_text("\\relax\n", encoding="utf-8")
        self.refused()
        kept.unlink()
        self.refused()
        secret = self.src.parent / "elsewhere.bbl"
        secret.write_text(BIBTEX, encoding="utf-8")
        os.symlink(secret, kept)
        self.refused()

    def test_a_point_reads_neither_the_page_nor_the_bbl(self):
        """GET /api/pair-place asks at points: one over the bibliography costs nothing and is refused as before."""
        request = location_input.PickRequest(self.pages, 1, (80.0, 140.0, 80.0, 140.0), SIZE, None, (SIZE,))
        unread = mock.Mock(side_effect=AssertionError("nothing is read for a point"))
        with (
            mock.patch.object(pick_source, "by_synctex", return_value=(str(self.D.build / "main.bbl"), 7, 7)),
            mock.patch.object(pick_source.PageWordsCache, "read", unread),
            mock.patch.object(built_source, "references_of", unread),
        ):
            got = pick_resolve.pick(self.D, request, ps.APP.location_service.context())
        self.assertEqual(got, pick_resolve.GeneratedFile(".bbl"))

    def test_an_entry_that_shares_its_first_line_is_refused(self):
        """Two entries written on one line cannot be told apart by lines."""
        self.bib.write_text(BIB.replace("}\n@article{Kim2023", "} @article{Kim2023"), encoding="utf-8")
        self.refused(box=rows_box(1, 2))


# One document per way of setting a bibliography: (packages, the lines that print it).
STYLES = {
    "plain": ("", r"\bibliographystyle{plain}\bibliography{refs}"),
    "natbib": (r"\usepackage[round]{natbib}", r"\bibliographystyle{abbrvnat}\bibliography{refs}"),
    "apalike": ("", r"\bibliographystyle{apalike}\bibliography{refs}"),
    "numeric": (r"\usepackage[style=numeric,backend=biber]{biblatex}\addbibresource{refs.bib}", r"\printbibliography"),
    "authoryear": (
        r"\usepackage[style=authoryear,backend=biber]{biblatex}\addbibresource{refs.bib}",
        r"\printbibliography",
    ),
}
TITLES = {
    "Kim2024a": "Thermal analysis of heat pumps in cold climates",
    "Kim2024b": "Thermal analysis of heat pumps in cold climates part {II}",
    "Kim2024c": "Erratum to thermal analysis of heat pumps in cold climates",
    "Muller2020": "Efficient flow-rate optimisation of refrigerant loops",
    "Park2019": "Robust scheduling of building envelopes under uncertainty",
}


# The text in front of a bibliography on the same page: seven lines, two headings among them.
BODY_TEXT = r"""\section{Intro}
Heat pumps move heat~\cite{Park2019}.
They do so in winter.

\section{Conclusion}
Control matters a lot~\cite{Kim2024a}.\nocite{*}
More work is needed.
"""


def look_alikes():
    """A .bib of TITLES: three entries of one author, year and journal, an accent, and a title that breaks lines."""
    return "".join(
        "@article{%s,\n  author = {%s},\n  title = {%s},\n  journal = {Energy and Buildings},\n"
        "  volume = {%d},\n  year = {%s},\n}\n\n"
        % (
            key,
            "M{\\\"u}ller, Jos{\\'e}" if key == "Muller2020" else "Kim, Ada",
            title,
            40 + at,
            key[-5:].strip("abcr"),
        )
        for at, (key, title) in enumerate(TITLES.items())
    )


class RealBibliographies(Base):
    """Real builds: latexmk, bibtex or biber, SyncTeX and pdftotext, and a drag around each printed entry."""

    def build(self, style):
        """Build a document that prints look_alikes in style; its page folder."""
        packages, prints = STYLES[style]
        self.main.write_text(
            "\\documentclass{article}\n\\usepackage[T1]{fontenc}\n%s\n\\begin{document}\nWorks.\n\\nocite{*}\n%s\n"
            "\\end{document}\n" % (packages, prints),
            encoding="utf-8",
        )
        (self.src / "refs.bib").write_text(look_alikes(), encoding="utf-8")
        built = ps.APP.build_requests.build_all(ps.APP.docs[0])
        self.assertIsInstance(built, (BuildOk, BuildOkWithErrors))
        return cur_pages(ps.APP.docs[0])

    def drags(self, pdf):
        """The box around each block of print below the heading, with its text, as pdftotext lays page 1 out."""
        words = pick_source.PageWordsCache().read(pdf, 1, None)
        heading = next(word for word in words if word.text == "References")
        rows = []
        for word in sorted(
            (w for w in words if w.top > heading.bottom and w.text != "1"), key=lambda w: w.top + w.bottom
        ):
            # A row is one of the middles of its words: an italic word's box is as tall as its font, not as the row.
            if not rows or word.top + word.bottom > rows[-1][0].top + rows[-1][0].bottom + 8:
                rows.append([])
            rows[-1].append(word)
        blocks = []
        left = min(word.left for row in rows for word in row)
        for row in rows:
            if min(word.left for word in row) < left + 12 and (
                not blocks or min(w.left for w in row) < min(w.left for w in blocks[-1][-1]) - 5 or len(blocks[-1]) > 1
            ):
                blocks.append([])
            blocks[-1].append(row)
        return blocks

    def dragged(self, pages, words):
        """What pick answers for the box around words of page 1, a point wider on each side."""
        size = subprocess.run(["pdfinfo", str(pages / "main.pdf")], capture_output=True, text=True, check=True).stdout
        width, height = (float(v) for v in size.split("Page size:")[1].split()[0:3:2])
        box = (
            min(w.left for w in words) - 1,
            min(w.top for w in words),
            max(w.right for w in words) + 1,
            max(w.bottom for w in words),
        )
        request = location_input.PickRequest(pages, 1, box, (width, height), None, ((width, height),))
        return pick_resolve.pick(ps.APP.docs[0], request, ps.APP.location_service.context())

    def below_text(self, style, between, option=""):
        """Build a document whose biblatex bibliography in style follows BODY_TEXT on its page, with between in front of
        the print command and option behind it. Returns the page folder, the page's words from the top without its
        number, and that command's line."""
        if subprocess.run(["kpsewhich", "biblatex.sty"], capture_output=True, check=False).returncode:
            pytest.skip("biblatex is not installed")
        self.main.write_text(
            "\\documentclass{article}\n\\usepackage[T1]{fontenc}\n"
            "\\usepackage[style=%s,backend=biber]{biblatex}\\addbibresource{refs.bib}\n\\begin{document}\n"
            "%s%s\\printbibliography%s\n\n\\end{document}\n" % (style, BODY_TEXT, between, option),
            encoding="utf-8",
        )
        (self.src / "refs.bib").write_text(look_alikes(), encoding="utf-8")
        built = ps.APP.build_requests.build_all(ps.APP.docs[0])
        self.assertIsInstance(built, (BuildOk, BuildOkWithErrors))
        pages = cur_pages(ps.APP.docs[0])
        words = [w for w in pick_source.PageWordsCache().read(pages / "main.pdf", 1, None) if w.text != "1"]
        command = self.main.read_text(encoding="utf-8").splitlines().index("\\printbibliography") + 1
        return pages, sorted(words, key=lambda w: w.top + w.bottom), command

    def check(self, style):
        """Every entry's own lines, dragged whole, answer that entry or nothing; most of them answer."""
        pages = self.build(style)
        lines = (self.src / "refs.bib").read_text(encoding="utf-8").splitlines()
        right = 0
        for block in self.drags(pages / "main.pdf"):
            words = [word for row in block for word in row]
            got = self.dragged(pages, words)
            if not isinstance(got, pick_resolve.Picked) or got.traced.via != "bib":
                continue
            entry = " ".join(lines[got.traced.lo - 1 : got.traced.hi]).lower()
            volume = entry.split("volume = {")[1].split("}")[0]
            self.assertIn(volume, " ".join(w.text for w in words), (style, entry))
            self.assertTrue(lines[got.traced.lo - 1].startswith("@article{"))
            self.assertEqual(lines[got.traced.hi - 1], "}")
            right += 1
        self.assertGreaterEqual(right, 4, style)

    @needs_tex("latexmk", "bibtex", "pdftoppm", "pdftotext", "synctex")
    def test_bibtex_styles(self):
        """Numbered, author-year with natbib, and author-year without it."""
        for style in ("plain", "natbib", "apalike"):
            with self.subTest(style=style):
                self.check(style)

    @needs_tex("latexmk", "biber", "pdftoppm", "pdftotext", "synctex")
    def test_biblatex_styles(self):
        """Numbered and author-year with biber."""
        if subprocess.run(["kpsewhich", "biblatex.sty"], capture_output=True, check=False).returncode:
            pytest.skip("biblatex is not installed")
        for style in ("numeric", "authoryear"):
            with self.subTest(style=style):
                self.check(style)

    @needs_tex("latexmk", "biber", "pdftoppm", "pdftotext", "synctex")
    def test_an_undecided_drag_below_body_text_stays_on_the_print_command(self):
        """The heading of a bibliography and all of its entries are no one entry. Where body text stands above them on the
        page they are answered with the line that prints them and a warning, as on a page of their own, and not with all
        of that text and a full score. A box drawn with some room above the heading, where SyncTeX names the text above
        it, is on the heading too, also where the command's option stands on a line of its own."""
        below = "\n[title={References}]"
        for style, between, option in (
            ("numeric-comp", "\n", ""),
            ("authoryear", "", ""),
            ("numeric-comp", "\n", below),
        ):
            pages, words, command = self.below_text(style, between, option)
            heading = next(at for at, word in enumerate(words) if word.text == "References")
            title = words[heading]
            room = dataclasses.replace(title, top=(words[heading - 1].bottom + 2 * title.top) / 3)
            above = pick_source.synctex_edit(pages / "main.pdf", 1, (room.left + room.right) / 2, room.top + 1)
            self.assertLess(above[1], command, "the room is the text's")
            for name, held in (("heading", [title]), ("heading with room", [room]), ("entries", words[heading + 1 :])):
                with self.subTest(style=style, option=option, drag=name):
                    body = location_http.pick_answer(self.dragged(pages, held))
                    self.assertEqual((body["name"], body["lo"], body["hi"]), ("main.tex", command, command))
                    self.assertEqual(body["score"], 0.0)
                    self.assertTrue(body["warn"])

    @needs_tex("latexmk", "biber", "pdftoppm", "pdftotext", "synctex")
    def test_a_drag_over_body_and_bibliography_keeps_the_body(self):
        """A drag that holds the last line of the text as well as the heading, or the entries too, is no drag on the
        bibliography alone: its range holds that line of the text."""
        pages, words, command = self.below_text("numeric-comp", "\n")
        last = next(at for at, word in enumerate(words) if word.text == "More")
        heading = next(at for at, word in enumerate(words) if word.text == "References")
        for name, held in (("heading", words[last : heading + 1]), ("entries", words[last:])):
            with self.subTest(drag=name):
                body = location_http.pick_answer(self.dragged(pages, held))
                self.assertEqual(body["name"], "main.tex")
                self.assertLessEqual(body["lo"], command - 2)
                self.assertGreaterEqual(body["hi"], command - 2)
