"""GET /api/pair-place on real builds of the made-up pair (tests/data/pair-corpus/made-up): a point on a Korean
paragraph lands on the English paragraph a person pairs with it, and where that paragraph prints.

The two papers are built with LaTeX - the figures replaced by a rule of the same line, so nothing outside the corpus
is needed - and the point is read independently of the code under test, from where pdftotext prints a word of the
paragraph. Block 12 of the source (line 34, "… 한 대와 1500 L …") pairs with block 11 of the translation (line 31,
"… a rated heating capacity of 18 kW …") in expected.json.

Run: uv run pytest -q src/limn/pins/location/tests/test_pair_place_tex.py
"""

import json
import re
import subprocess
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from unittest import mock

from limn.builds import document_store, page_folder_store
from limn.builds.values import BuildOk
from limn.pins.location import source
from limn.runtime.documents import Doc, PairDecl

from helpers import Base, needs_tex, needs_tex_files, ps, req, set_config, split_resp

CORPUS = Path(__file__).resolve().parents[5] / "tests" / "data" / "pair-corpus" / "made-up"
FIGURE = re.compile(r"\\includegraphics\[[^]]*\]\{[^}]*\}")
KR_FILE, EN_FILE = "paper/paper_kr.tex", "paper/paper_en.tex"
KR_LINE, EN_LINE = 34, 31  # blocks 12 and 11, a one-to-one pair of expected.json


def word_boxes(pdf: Path) -> list[tuple[int, str, float, float, float, float]]:
    """Every word pdftotext prints in pdf: (page, text, x0, y0, x1, y1) in points from the page's top left."""
    xml = subprocess.check_output(["pdftotext", "-bbox", str(pdf), "-"], timeout=60)
    out = []
    for number, page in enumerate(ET.fromstring(xml).findall(".//{*}page"), 1):
        for word in page.findall("{*}word"):
            box = [float(word.attrib[k]) for k in ("xMin", "yMin", "xMax", "yMax")]
            out.append((number, word.text or "", *box))
    return out


def find_words(words, *texts: str) -> tuple[int, float, float, float, float]:
    """The first place texts are printed one after another: (page, x0, y0, x1, y1) of the last of them."""
    for k in range(len(words) - len(texts) + 1):
        if all(words[k + j][1] == text for j, text in enumerate(texts)):
            return words[k + len(texts) - 1][0], *words[k + len(texts) - 1][2:]
    raise AssertionError("%r is not printed" % (texts,))


class PairPlaceTex(Base):
    """The made-up pair served as ms (paper_kr.tex) and en (paper_en.tex) from one folder, linked, and built."""

    def serve(self, twocolumn=False, papers=None):
        """Write both papers (one column, or two; the text of papers by name in place of the corpus's), serve them as
        the pair ms=en and build both."""
        folder = self.src / "paper"
        folder.mkdir()
        for name in ("paper_kr.tex", "paper_en.tex"):
            text = papers[name] if papers else (CORPUS / name).read_text(encoding="utf-8")
            text = FIGURE.sub(r"\\rule{0.8\\linewidth}{3cm}", text)
            if twocolumn:
                text = text.replace("\\documentclass[11pt]{article}", "\\documentclass[11pt,twocolumn]{article}", 1)
            (folder / name).write_text(text, encoding="utf-8")
        paths = ps.APP.C.paths
        ps.APP.set_docs(
            [
                Doc("ms", "본문", "tex", folder, folder / "paper_kr.tex", paths=paths),
                Doc("en", "English", "tex", folder, folder / "paper_en.tex", paths=paths),
            ]
        )
        self.addCleanup(ps.APP.set_docs, None)
        set_config(pairs=(PairDecl("ms", "en"),))
        for doc in ps.APP.docs:
            self.assertIsInstance(ps.APP.build_requests.build_all(doc), BuildOk)

    def build_of(self, key):
        """(page folder name, its PDF, every page's (width, height) in points) of document key's build on screen."""
        doc = next(d for d in ps.APP.docs if d.key == key)
        pages = document_store.cur_pages(doc)
        sizes = [(p["pt_w"], p["pt_h"]) for p in page_folder_store.page_sizes(pages, ps.APP.C.dpi)]
        return pages.name, document_store.cur_pdf(doc, pages), sizes

    def ask(self, query):
        """GET /api/pair-place?<query>, which must answer 200; its body."""
        status, _, body = split_resp(self.talk(req("GET", "/api/pair-place?" + query)))
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def point_on(self, key, *texts):
        """The query of a point at the middle of the last of texts as document key's build prints them."""
        build, pdf, sizes = self.build_of(key)
        page, x0, y0, x1, y1 = find_words(word_boxes(pdf), *texts)
        width, height = sizes[page - 1]
        return "doc=%s&page=%d&x=%f&y=%f&pdf_build=%s" % (
            key,
            page,
            (x0 + x1) / 2 / width,
            (y0 + y1) / 2 / height,
            build,
        )

    def assert_prints_at(self, side, key, *texts):
        """side's page is where document key's build prints texts, measured on that build, and its boxes cover them."""
        build, pdf, sizes = self.build_of(key)
        page, _, y0, _, y1 = find_words(word_boxes(pdf), *texts)
        middle = (y0 + y1) / 2 / sizes[page - 1][1]
        self.assertEqual((side["page"], side["pdf_build"]), (page, build), side)
        self.assertLessEqual(side["y"], middle)
        on_page = [b["frac"] for b in side["boxes"] if b["page"] == page]
        self.assertTrue(any(y - 0.01 <= middle <= y + h + 0.01 for _, y, _, h in on_page), side)

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_a_point_on_a_korean_paragraph_lands_on_its_english_paragraph(self):
        """The point on "1500" in the source paragraph answers the translation paragraph and where it prints; after
        two lines are added above the paragraph, unbuilt, the same point answers the same place - the build's line
        record carries the lines - and its own lines two lower."""
        needs_tex_files(self, "kotex.sty")
        self.serve()
        query = self.point_on("ms", "대와", "1500")
        body = self.ask(query)
        self.assertEqual((body["pair"], body["linked"], body["level"]), ("en", True, "block"), body)
        self.assertEqual(body["to"]["ranges"], [{"file": EN_FILE, "lo": EN_LINE, "hi": EN_LINE}])
        self.assertEqual(body["from"]["ranges"], [{"file": KR_FILE, "lo": KR_LINE, "hi": KR_LINE}])
        self.assert_prints_at(body["to"], "en", "capacity", "of", "18")
        self.assert_prints_at(body["from"], "ms", "대와", "1500")
        kr = self.src / KR_FILE
        kr.write_text(
            kr.read_text(encoding="utf-8").replace("\\maketitle\n", "\\maketitle\n\n새로 넣은 단락 하나.\n", 1),
            encoding="utf-8",
        )
        again = self.ask(query)
        self.assertEqual(again["to"]["ranges"], body["to"]["ranges"])
        self.assertEqual((again["to"]["page"], again["to"]["pdf_build"]), (body["to"]["page"], body["to"]["pdf_build"]))
        self.assertEqual(again["from"]["ranges"], [{"file": KR_FILE, "lo": KR_LINE + 2, "hi": KR_LINE + 2}])

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_a_float_is_placed_where_the_build_set_it(self):
        """A figure or table asked by its lines, whatever its placement says, answers a page and top at or above its own
        caption and not above its box: not the paragraph it stands beside in the manuscript, and never not_in_build. The
        caption is read from the page independently of the code under test."""
        floats = [("figure", "t"), ("figure", "b"), ("table", "t"), ("figure", "h")]
        prose = "Prose that runs on for some while and fills a few printed lines of the page it is on. " * 4
        lines = ["\\documentclass[11pt]{article}", "\\begin{document}"]
        begins = []
        for number, (name, where) in enumerate(floats, 1):
            lines += [prose, ""] * 5
            begins.append(len(lines) + 1)
            lines += ["\\begin{%s}[%s]" % (name, where), "\\centering", "\\rule{5cm}{4cm}"]
            lines += ["\\caption{Caption%d}" % number, "\\label{float:%d}" % number, "\\end{%s}" % name, ""]
            lines += [prose, ""] * 5
        text = "\n".join([*lines, "\\end{document}", ""])
        self.serve(papers=dict.fromkeys(("paper_kr.tex", "paper_en.tex"), text))
        _, pdf, sizes = self.build_of("en")
        words = word_boxes(pdf)
        for number, begin in enumerate(begins, 1):
            with self.subTest(float=floats[number - 1]):
                side = self.ask("doc=ms&file=%s&lo=%d&hi=%d" % (KR_FILE, begin, begin))["to"]
                self.assertEqual(side["ranges"], [{"file": EN_FILE, "lo": begin, "hi": begin + 5}])
                page, _, y0, _, y1 = find_words(words, "Caption%d" % number)
                self.assertEqual(side.get("page"), page, side)
                caption = (y0 + y1) / 2 / sizes[page - 1][1]
                box = next(piece["frac"] for piece in side["boxes"] if piece["page"] == page)
                self.assertEqual(side["y"], box[1])
                self.assertTrue(box[1] < caption < box[1] + box[3], side)

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_the_middle_of_a_two_column_page_takes_the_left_column(self):
        """On a two-column build the middle of the page is the gap between the columns: the answer is a block of the
        left column."""
        needs_tex_files(self, "kotex.sty")
        self.serve(twocolumn=True)
        build, _, sizes = self.build_of("ms")
        self.assertGreaterEqual(len(sizes), 2)
        body = self.ask("doc=ms&page=2&x=0.5&y=0.5&pdf_build=%s" % build)
        self.assertNotEqual(body["level"], "none", body)
        on_page = [b["frac"] for b in body["from"]["boxes"] if b["page"] == 2]
        self.assertTrue(on_page, body)
        self.assertLess(min(x for x, _, _, _ in on_page), 0.5, body)

    @needs_tex("latexmk", "pdftoppm", "pdftotext", "synctex")
    def test_a_point_with_no_text_near_it_answers_none_reading_the_page_once(self):
        """#612: a point is traced at up to nine probe points around it, and a point with no text near any of them
        answers level none only after all nine. Each probe read the whole page's words (pdftotext -bbox) after
        cropping one point of it (pdftotext again), and started SyncTeX four times at that one place - about 0.4 s
        on a laptop. All nine probes are still asked, each at its own place, but the page's words are read once for
        every probe, a point is not cropped, and SyncTeX starts at most twice at each place (to trace it, and to tell
        no_source_here from no_text_here).

        The points - the foot of the last page, the top left corner of the first - print no word anywhere the probes
        reach (0.2 of the page to either side, 0.06 below), read from the build independently of the code under test."""
        needs_tex_files(self, "kotex.sty")
        self.serve()
        build, pdf, sizes = self.build_of("ms")
        words = word_boxes(pdf)
        last = len(sizes)
        run = subprocess.run
        for page, x, y in ((last, 0.5, 0.94), (1, 0.1, 0.005)):
            with self.subTest(page=page, x=x, y=y):
                width, height = sizes[page - 1]
                reach = ((x - 0.2) * width, y * height, (x + 0.2) * width, (y + 0.06) * height)
                near = [
                    w
                    for w in words
                    if w[0] == page and w[2] < reach[2] and reach[0] < w[4] and w[3] < reach[3] and reach[1] < w[5]
                ]
                self.assertEqual(near, [], "the probes would reach a printed word")
                started: Counter[str] = Counter()
                places: Counter[tuple[str, str]] = Counter()

                def counted(command, started=started, places=places, **kwargs):
                    """Start the real tool, counted in started by its name and first argument, and a `synctex edit`
                    in places by the point of its -o argument."""
                    started[" ".join(command[:2])] += 1
                    if command[:2] == ["synctex", "edit"]:
                        _, at_x, at_y, _ = command[3].split(":", 3)
                        places[at_x, at_y] += 1
                    return run(command, **kwargs)

                with mock.patch.object(source.subprocess, "run", side_effect=counted):
                    body = self.ask("doc=ms&page=%d&x=%f&y=%f&pdf_build=%s" % (page, x, y, build))
                self.assertEqual(body["level"], "none", body)
                self.assertLessEqual(started["pdftotext -bbox"], 1, started)
                self.assertEqual(started["pdftotext -f"], 0, started)
                self.assertEqual(len(places), 9, places)
                self.assertLessEqual(max(places.values()), 2, places)
