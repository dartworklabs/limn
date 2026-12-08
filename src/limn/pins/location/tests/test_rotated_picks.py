"""A PDF rotation and pdflscape's separately turned body both preserve pick and mark coordinates."""

import json
import os
import shlex
import shutil
import subprocess
import xml.etree.ElementTree as ET
from unittest import mock

from limn.builds import artifacts
from limn.builds.artifacts import BuildOk

from helpers import Base, needs_tex, needs_tex_files, pick, ps, req, split_resp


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
        folder = artifacts.cur_pages(doc)
        sizes = artifacts.page_sizes(folder, ps.APP.C.dpi)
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
        folder = artifacts.cur_pages(doc)
        sizes = artifacts.page_sizes(folder, ps.APP.C.dpi)
        words = ET.fromstring(subprocess.check_output(["pdftotext", "-bbox", str(folder / "main.pdf"), "-"]))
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
        return json.loads(out)["levels"][0]["boxes"]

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
    def test_legacy_pdf_uses_its_own_geometry(self):
        """The published pages can outlive their PDF copy; SyncTeX and geometry then read the same output."""
        words, _, page = self.build_page(preamble=r"\pdfpageattr{/Rotate 270}")
        doc = ps.APP.docs[0]
        pdf = artifacts.cur_pages(doc) / doc.pdf_name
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
            pdf = artifacts.cur_pages(ps.APP.docs[0]) / "main.pdf"
            replacement = pdf.with_suffix(".copy")
            shutil.copy2(pdf, replacement)
            replacement.replace(pdf)
            self.assertTrue(self.snippet_boxes("top.tex"))
            self.assertEqual(log.read_bytes(), b"probe\n")
            self.assertTrue(self.snippet_boxes("bottom.tex"))
            self.assertEqual(log.read_bytes(), b"probe\n")
