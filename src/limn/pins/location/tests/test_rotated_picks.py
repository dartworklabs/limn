"""A PDF rotation, pdflscape's separately turned body and a crop box all preserve pick and mark coordinates."""

import json
import os
import shlex
import shutil
import subprocess
import xml.etree.ElementTree as ET
from unittest import mock

from limn.administration import serve_documents as startup_documents
from limn.builds import document_store, page_folder_store
from limn.builds.values import BuildOk

from helpers import MINI_PDF, Base, needs_tex, needs_tex_files, pick, ps, req, split_resp

WORDS = ((60, 400, "Alpha"), (60, 250, "Bravo"), (210, 150, "Charlie"))


def text_pdf(attributes: str, words=WORDS) -> bytes:
    """A PDF of one page with these page attributes that prints words, each (x, y, text) with its baseline from the
    bottom left corner, in 12 pt Helvetica."""
    text = b"".join(b"BT /F1 12 Tf %d %d Td (%s) Tj ET " % (x, y, word.encode()) for x, y, word in words)
    fonts = b"/Resources << /Font << /F1 5 0 R >> >>"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R %s /Contents 4 0 R %s >>" % (attributes.encode(), fonts),
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(text), text),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    table = b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    trailer = b"trailer << /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % len(out)
    return out + b"xref\n0 6\n0000000000 65535 f \n" + table + trailer


PAPER = "/MediaBox [0 0 400 500]"
CROP = PAPER + " /CropBox [40 30 380 440]"
# Where pdf.js shows WORDS on a page of CROP, as (left, baseline, right) from the top left: 40 pt and 60 pt are cut off.
SHOWN = {"Alpha": (20, 40, 52), "Bravo": (20, 190, 52), "Charlie": (170, 290, 209)}


def drag_over(left: float, baseline: float, right: float, *, thin: bool, height: float | None = None) -> dict:
    """A drag over a word shown at left, baseline and right: over all of it, or thin, one point high along its middle,
    which pdftotext's crop reads nothing in. With height the page is turned by 90 degrees and this is its height."""
    x0, x1 = left - 2, right + 2
    y0, y1 = (baseline - 6, baseline - 5) if thin else (baseline - 12, baseline + 4)
    if height is not None:
        x0, y0, x1, y1 = height - y1, x0, height - y0, x1
    return dict(page=1, x0=x0, y0=y0, x1=x1, y1=y1)


class CroppedViewOnlyPicks(Base):
    """A PDF registered to be read only, whose pages show a part of their paper (a publisher's or a scanner's crop)."""

    def setUp(self):
        """A LaTeX document beside the PDF under test."""
        super().setUp()
        (self.src / "paper.pdf").write_bytes(MINI_PDF)
        docs = startup_documents.make_docs(["ms=Body:main.tex", "paper=Paper:paper.pdf"], self.src, ps.APP.C.paths)
        ps.APP.set_docs(docs)
        self.paper = docs[1]

    def tearDown(self):
        """Back to the single document before the fixture removes the manuscript."""
        ps.APP.set_docs(None)
        super().tearDown()

    def draw(self, attributes: str, words=WORDS) -> dict:
        """Draw a page of these attributes that prints words, and answer its size as the viewer lays it out."""
        (self.src / "paper.pdf").write_bytes(text_pdf(attributes, words))
        self.assertIsInstance(ps.APP.build_requests.build_all(self.paper), BuildOk)
        return page_folder_store.page_sizes(document_store.cur_pages(self.paper), ps.APP.C.dpi)[0]

    def assert_quotes(self, word: str, box: dict):
        """A drag over box quotes word and nothing beside it."""
        got = pick(box, doc=self.paper)
        self.assertEqual((got.get("kind"), got.get("quote")), ("region", word), got)

    @needs_tex("pdfinfo", "pdftoppm", "pdftotext")
    def test_a_drag_quotes_the_word_under_it(self):
        """The page is drawn as large as its crop, and a drag over a word quotes it: one over the whole word and a thin
        one along it, upright and turned by a quarter. At the same distance from the paper's own corner the page prints
        another word, which a drag not moved by what is cut off would quote."""
        # What stands where a drag on the crop would land on the paper: the shown place, measured from its corner.
        upright = tuple((left, 500 - baseline, "Decoy") for left, baseline, _ in SHOWN.values())
        turned = tuple((left, 409 - baseline, "Decoy") for left, baseline, _ in SHOWN.values())
        for attributes, decoys, size, height in (
            (CROP, upright, (340, 410), None),
            (CROP + " /Rotate 90", turned, (410, 340), 410),
        ):
            shown = self.draw(attributes, WORDS + decoys)
            with self.subTest(attributes, measured="page"):
                self.assertAlmostEqual(shown["pt_w"], size[0], delta=0.5)
                self.assertAlmostEqual(shown["pt_h"], size[1], delta=0.5)
            for word, place in SHOWN.items():
                for thin in (False, True):
                    with self.subTest(attributes, word=word, thin=thin):
                        self.assert_quotes(word, drag_over(*place, thin=thin, height=height))

    @needs_tex("pdfinfo", "pdftoppm", "pdftotext")
    def test_a_word_the_crop_cuts_is_quoted_whole_and_one_beside_the_page_is_not(self):
        """A drag along a line that runs over the left edge of the crop reads the cut word as the text has it, and a
        point reads it too. A word that lies wholly beside the crop is on no part of the page."""
        self.draw(CROP, ((25, 250, "Bravo"), (100, 250, "Delta"), (2, 250, "Off")))
        self.assert_quotes("Bravo Delta", dict(page=1, x0=0, x1=300, y0=184, y1=185))
        self.assert_quotes("Bravo", dict(page=1, x0=5, x1=5, y0=185, y1=185))

    @needs_tex("pdfinfo", "pdftoppm", "pdftotext")
    def test_a_word_over_the_edge_of_the_paper_is_quoted(self):
        """A word printed over the paper's left edge begins left of zero; a thin drag along what shows of it reads it."""
        self.draw(PAPER, ((-5, 250, "Bravo"),))
        self.assert_quotes("Bravo", dict(page=1, x0=0, x1=30, y0=244, y1=245))

    @needs_tex("pdfinfo", "pdftoppm", "pdftotext")
    def test_a_crop_with_no_area_shows_the_whole_paper(self):
        """pdf.js shows the MediaBox when no part of the paper lies in the CropBox: beside the paper, touching its edge
        or without a width or a height. The page keeps its own size, its turn and its text."""
        places = {word: (x, 500 - y, x + 36) for x, y, word in WORDS}
        for crop in ("500 600 700 900", "400 0 600 500", "100 100 100 400", "40 200 380 200"):
            for turn, size, height in (("", (400, 500), None), (" /Rotate 90", (500, 400), 500)):
                shown = self.draw(PAPER + f" /CropBox [{crop}]" + turn)
                with self.subTest(crop + turn, measured="page"):
                    self.assertAlmostEqual(shown["pt_w"], size[0], delta=0.5)
                    self.assertAlmostEqual(shown["pt_h"], size[1], delta=0.5)
                for word, place in places.items():
                    for thin in (False, True):
                        with self.subTest(crop + turn, word=word, thin=thin):
                            self.assert_quotes(word, drag_over(*place, thin=thin, height=height))

    @needs_tex("pdfinfo", "pdftoppm", "pdftotext")
    def test_a_poppler_whose_pdftotext_knows_no_crop_box_reads_the_same_words(self):
        """pdftotext takes -cropbox since Poppler 21.03. An older one prints nothing for it and exits 99, and a thin
        drag must quote its word there too, on an ordinary page and on a cropped one."""
        tools = self.src.parent / "old-poppler"
        tools.mkdir()
        old = tools / "pdftotext"
        old.write_text(
            '#!/bin/sh\nfor arg in "$@"; do [ "$arg" = -cropbox ] && exit 99; done\nexec %s "$@"\n'
            % shlex.quote(shutil.which("pdftotext")),
            encoding="utf-8",
        )
        old.chmod(0o755)
        whole = {word: (x, 500 - y, x + 36) for x, y, word in WORDS}
        with mock.patch.dict(os.environ, PATH=str(tools) + os.pathsep + os.environ["PATH"]):
            for attributes, places in ((PAPER, whole), (CROP, SHOWN)):
                self.draw(attributes)
                for word, place in places.items():
                    with self.subTest(attributes, word=word):
                        self.assert_quotes(word, drag_over(*place, thin=True))


class RotatedPicks(Base):
    """Exercise the normal build and pick with the drag measured independently by Poppler."""

    @needs_tex("latexmk", "pdflatex", "pdfinfo", "pdftoppm", "pdftotext", "synctex")
    def test_drag_and_range_land_on_the_same_printed_word(self):
        """The body rotates separately on page 2 and follows /Rotate alone on the other pages."""
        needs_tex_files(self, "pdflscape.sty")
        inputs = []
        for page in range(1, 6):
            for name, word in (("top", "Scarlet"), ("middle", "Amber"), ("bottom", "Ochre")):
                (self.src / f"{name}{page}.tex").write_text(word + " travels south.\\par\n", encoding="utf-8")
            inputs.append(r"\vfill".join(rf"\input{{{name}{page}}}" for name in ("top", "middle", "bottom")))
        self.main.write_text(
            "\n".join(
                [
                    r"\documentclass[letterpaper]{article}",
                    r"\usepackage{pdflscape}",
                    r"\begin{document}",
                    inputs[0],
                    r"\begin{landscape}",
                    inputs[1],
                    r"\end{landscape}",
                    *(
                        rf"\pdfpageattr{{/Rotate {angle}}}{body}\clearpage"
                        for angle, body in zip((90, 180, 270), inputs[2:], strict=True)
                    ),
                    r"\end{document}",
                ]
            ),
            encoding="utf-8",
        )
        doc = ps.APP.docs[0]
        self.assertIsInstance(ps.APP.build_requests.build_all(doc), BuildOk)
        folder = document_store.cur_pages(doc)
        sizes = page_folder_store.page_sizes(folder, ps.APP.C.dpi)
        xml = subprocess.check_output(["pdftotext", "-bbox", str(folder / "main.pdf"), "-"])
        pages = ET.fromstring(xml).findall(".//{*}page")
        self.assertEqual(len(pages), 5)
        for page, words in enumerate(pages, 1):
            for name, word in (("middle", "Amber"), ("bottom", "Ochre"), ("top", "Scarlet")):
                with self.subTest(page=page, word=word):
                    found = next(node for node in words.findall("{*}word") if node.text == word)
                    x0, y0, x1, y1 = (float(found.attrib[k]) for k in ("xMin", "yMin", "xMax", "yMax"))
                    got = pick(dict(page=page, x0=x0 - 2, y0=y0 - 2, x1=x1 + 2, y1=y1 + 2, pdf_build=folder.name))
                    self.assertEqual(got.get("file"), str(self.src / f"{name}{page}.tex"), got)
                    self.assertIn(word, got["quote"])
                    width, height = sizes[page - 1]["pt_w"], sizes[page - 1]["pt_h"]
                    cx, cy = (x0 + x1) / (2 * width), (y0 + y1) / (2 * height)
                    level = next(level for level in got["levels"] if level["level"] == got["default_level"])
                    self.assertTrue(
                        any(
                            x <= cx <= x + w and y <= cy <= y + h
                            for piece in level["boxes"]
                            if piece["page"] == page
                            for x, y, w, h in [piece["frac"]]
                        ),
                        level["boxes"],
                    )

    def build_page(self, preamble="", begin="", end=""):
        """Render three separate inputs and independently measure the printed words on the last page."""
        for name, word in (("top", "Scarlet"), ("middle", "Amber"), ("bottom", "Ochre")):
            (self.src / (name + ".tex")).write_text(word + " travels west.\\par\n", encoding="utf-8")
        self.main.write_text(
            "\n".join(
                [
                    r"\documentclass[letterpaper]{article}",
                    r"\pdfpagewidth=\paperwidth \pdfpageheight=\paperheight",
                    preamble,
                    r"\begin{document}",
                    begin,
                    r"\input{top}",
                    r"\vfill",
                    r"\input{middle}",
                    r"\vfill",
                    r"\input{bottom}",
                    end,
                    r"\end{document}",
                ]
            ),
            encoding="utf-8",
        )
        doc = ps.APP.docs[0]
        self.assertIsInstance(ps.APP.build_requests.build_all(doc), BuildOk)
        folder = document_store.cur_pages(doc)
        sizes = page_folder_store.page_sizes(folder, ps.APP.C.dpi)
        words = ET.fromstring(
            subprocess.check_output(["pdftotext", "-bbox", "-cropbox", str(folder / "main.pdf"), "-"])
        )
        page = words.findall(".//{*}page")[-1]
        return (
            {
                n.text: tuple(float(n.attrib[k]) for k in ("xMin", "yMin", "xMax", "yMax"))
                for n in page.findall("{*}word")
            },
            sizes[-1],
            len(sizes),
        )

    def snippet_boxes(self, file):
        """Measure the line's forward marks without relying on the file returned by inverse selection."""
        code, _, out = split_resp(self.talk(req("GET", f"/api/snippet?file={file}&lo=1&hi=1&levels=1&boxes=1")))
        self.assertEqual(code, 200, out)
        return json.loads(out)["levels"][0].get("boxes", [])

    @needs_tex("latexmk", "pdflatex", "pdfinfo", "pdftoppm", "pdftotext", "synctex")
    def test_landscape_line_numbers_keep_a_single_line_mark(self):
        """A number beside the landscape body must not create a second piece or inflate the line's height."""
        needs_tex_files(self, "lineno.sty", "pdflscape.sty")
        words, size, _ = self.build_page(
            r"\usepackage{lineno,pdflscape}", r"\linenumbers\begin{landscape}", r"\end{landscape}"
        )
        boxes = self.snippet_boxes("top.tex")
        self.assertEqual(len(boxes), 1, boxes)
        _, y, _, h = boxes[0]["frac"]
        top, bottom = words["Scarlet"][1], words["Scarlet"][3]
        height = size["pt_h"]
        self.assertLessEqual(h * height, (bottom - top) * 1.5)
        self.assertLess(y * height, (top + bottom) / 2)
        self.assertGreater((y + h) * height, (top + bottom) / 2)

    @needs_tex("latexmk", "pdflatex", "pdfinfo", "pdftoppm", "pdftotext", "synctex")
    def test_rotated_media_box_shares_the_upright_anchor(self):
        """A quarter turn of the same MediaBox rotates the upright marks and preserves its inverse answers."""
        for media in ("36 72 648 864", "0 72 612 792"):
            attrs = f"/MediaBox [{media}] /CropBox [{media}]"
            upright = {}
            for angle in (0, 90):
                words, _, page = self.build_page(preamble=rf"\pdfpageattr{{/Rotate {angle} {attrs}}}")
                for file, word in (("top.tex", "Scarlet"), ("bottom.tex", "Ochre")):
                    x0, y0, x1, y1 = words[word]
                    boxes = self.snippet_boxes(file)
                    self.assertEqual(len(boxes), 1)
                    x, y, w, h = boxes[0]["frac"]
                    name = pick(dict(page=page, x0=x0 - 2, x1=x1 + 2, y0=y0 - 2, y1=y1 + 2)).get("name")
                    if angle == 0:
                        upright[file] = ((1 - y - h, x, h, w), name)
                        continue
                    with self.subTest(media=media, word=word):
                        expected, upright_name = upright[file]
                        for actual, value in zip((x, y, w, h), expected, strict=True):
                            self.assertAlmostEqual(actual, value)
                        self.assertEqual(name, upright_name)

    @needs_tex("latexmk", "pdflatex", "pdfinfo", "pdftoppm", "pdftotext", "synctex")
    def test_bottom_trim_preserves_the_printed_word_on_a_turned_page(self):
        """With the top of letter paper untouched, both marks still cover their independent Poppler word boxes."""
        words, size, page = self.build_page(
            preamble=r"\pdfpageattr{/Rotate 90 /MediaBox [0 72 612 792] /CropBox [0 72 612 792]}"
        )
        for file, word in (("top.tex", "Scarlet"), ("bottom.tex", "Ochre")):
            with self.subTest(file=file):
                x0, y0, x1, y1 = words[word]
                boxes = self.snippet_boxes(file)
                self.assertEqual(len(boxes), 1)
                x, y, w, h = boxes[0]["frac"]
                self.assertTrue(x < (x0 + x1) / (2 * size["pt_w"]) < x + w, boxes)
                self.assertTrue(y < (y0 + y1) / (2 * size["pt_h"]) < y + h, boxes)
                got = pick(dict(page=page, x0=x0 - 2, x1=x1 + 2, y0=y0 - 2, y1=y1 + 2))
                self.assertEqual(got.get("name"), file)

    @needs_tex("latexmk", "pdflatex", "pdfinfo", "pdftoppm", "pdftotext", "synctex")
    def test_a_cropped_page_is_drawn_and_picked_where_the_viewer_shows_it(self):
        """pdf.js shows the CropBox alone. A page whose CropBox is smaller than its paper, by another width on every
        side, is drawn at that size, and a drag over a printed word answers its text, its file and a mark on it."""
        needs_tex_files(self, "pdflscape.sty")
        crop = r"\pdfpagesattr{/CropBox [100 70 580 720]}"
        cases = [
            ("upright", crop, "", "", (480, 650)),
            *((f"rotated {a}", crop + rf"\pdfpageattr{{/Rotate {a}}}", "", "", None) for a in (90, 180, 270)),
            (
                "pdflscape",
                crop + r"\usepackage{pdflscape}",
                r"\begin{landscape}",
                r"\end{landscape}",
                (650, 480),
            ),
        ]
        for name, preamble, begin, end, shown in cases:
            words, size, page = self.build_page(preamble, begin, end)
            if shown is None:
                shown = (480, 650) if name == "rotated 180" else (650, 480)
            with self.subTest(name, measured="page"):
                self.assertAlmostEqual(size["pt_w"], shown[0], delta=0.5)
                self.assertAlmostEqual(size["pt_h"], shown[1], delta=0.5)
            for file, word in (("top.tex", "Scarlet"), ("middle.tex", "Amber"), ("bottom.tex", "Ochre")):
                with self.subTest(name, word=word):
                    x0, y0, x1, y1 = words[word]
                    got = pick(dict(page=page, x0=x0 - 2, x1=x1 + 2, y0=y0 - 2, y1=y1 + 2))
                    self.assertEqual((got.get("name"), got.get("quote")), (file, word), got)
                    boxes = self.snippet_boxes(file)
                    self.assertEqual(len(boxes), 1, boxes)
                    x, y, w, h = boxes[0]["frac"]
                    self.assertTrue(x < (x0 + x1) / (2 * shown[0]) < x + w, boxes)
                    self.assertTrue(y < (y0 + y1) / (2 * shown[1]) < y + h, boxes)
                    # The mark is as high as the line: about the word's own height, not a block beside it.
                    line, printed = (h * shown[1], y1 - y0) if w * shown[0] > h * shown[1] else (w * shown[0], x1 - x0)
                    self.assertLess(line, 2.5 * printed, boxes)

    @needs_tex("latexmk", "pdflatex", "pdfinfo", "pdftoppm", "pdftotext", "synctex")
    def test_a_drag_beyond_one_paragraph_answers_on_a_cropped_page_as_on_the_whole_paper(self):
        """Which lines a drag over several texts is on is told by the words it holds, which are read from the whole
        paper. On a page that shows a part of it they are moved as the drag is; else a drag from a list over the
        paragraph below it would hold other words, and leave the paragraph out."""
        items = ["\\begin{itemize}", "\\item Birch stands near.", "\\item Cedar stands far.", "\\end{itemize}"]
        text = "\n".join([*items, "", "Alder trees stand on the right bank."])
        answers = []
        for crop in ("", r"\pdfpagesattr{/CropBox [100 70 580 720]}"):
            words, size, page = self.build_page(crop, end=text)
            box = dict(x0=words["Cedar"][0] - 2, y0=words["Cedar"][1] - 1, x1=size["pt_w"], y1=words["Alder"][3] + 1)
            got = pick(dict(page=page, **box))
            lines = self.main.read_text(encoding="utf-8").splitlines()
            answers.append((got["name"], "\n".join(lines[got["lo"] - 1 : got["hi"]]), got["quote"]))
        self.assertEqual(answers[0][:2], ("main.tex", text))
        self.assertEqual(answers[1], answers[0])

    @needs_tex("latexmk", "pdflatex", "pdfinfo", "pdftoppm", "pdftotext", "synctex")
    def test_a_line_outside_the_crop_box_has_no_mark(self):
        """A line the CropBox cuts off is on no part of the page shown, so nothing is drawn for it."""
        self.build_page(preamble=r"\pdfpagesattr{/CropBox [100 300 580 720]}")
        self.assertEqual(len(self.snippet_boxes("top.tex")), 1)
        self.assertEqual(self.snippet_boxes("bottom.tex"), [])

    @needs_tex("latexmk", "pdflatex", "pdfinfo", "pdftoppm", "pdftotext", "synctex")
    def test_legacy_pdf_uses_its_own_geometry(self):
        """The published pages can outlive their PDF copy; SyncTeX and geometry then read the same output."""
        words, _, page = self.build_page(preamble=r"\pdfpageattr{/Rotate 270}")
        doc = ps.APP.docs[0]
        pdf = document_store.cur_pages(doc) / doc.pdf_name
        self.assertTrue((doc.out / doc.pdf_name).is_file())
        expected = self.snippet_boxes("bottom.tex")
        self.assertTrue(expected)
        pdf.rename(pdf.with_suffix(".saved"))
        x0, y0, x1, y1 = words["Ochre"]
        got = pick(dict(page=page, x0=x0 - 2, x1=x1 + 2, y0=y0 - 2, y1=y1 + 2))
        self.assertEqual(got.get("name"), "bottom.tex", got)
        self.assertEqual(self.snippet_boxes("bottom.tex"), expected)

    @needs_tex("latexmk", "pdflatex", "pdfinfo", "pdftoppm", "pdftotext", "synctex")
    def test_upright_document_reuses_geometry_across_files_and_pages(self):
        """A second request for another file on a different page should launch no geometry probe."""
        self.build_page(begin=r"\input{top}\clearpage")
        folder = self.src.parent / "tools"
        folder.mkdir()
        log = folder / "calls"
        wrapper = folder / "pdfinfo"
        wrapper.write_text(
            f'#!/bin/sh\necho probe >> {shlex.quote(str(log))}\nexec {shlex.quote(shutil.which("pdfinfo"))} "$@"\n',
            encoding="utf-8",
        )
        wrapper.chmod(0o755)
        with mock.patch.dict(os.environ, PATH=str(folder) + os.pathsep + os.environ["PATH"]):
            self.assertTrue(self.snippet_boxes("top.tex"))
            before = log.read_bytes() if log.exists() else b""
            self.assertTrue(self.snippet_boxes("bottom.tex"))
            self.assertEqual(log.read_bytes() if log.exists() else b"", before)
            self.assertEqual(before, b"")
            # A new inode with identical bytes and timestamps stands in for a replacement or a cold publication.
            pdf = document_store.cur_pages(ps.APP.docs[0]) / "main.pdf"
            replacement = pdf.with_suffix(".copy")
            shutil.copy2(pdf, replacement)
            replacement.replace(pdf)
            self.assertTrue(self.snippet_boxes("top.tex"))
            self.assertEqual(log.read_bytes(), b"probe\n")
            self.assertTrue(self.snippet_boxes("bottom.tex"))
            self.assertEqual(log.read_bytes(), b"probe\n")
