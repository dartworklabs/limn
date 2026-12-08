"""A PDF rotation and pdflscape's separately turned body both preserve pick and mark coordinates."""

import subprocess
import xml.etree.ElementTree as ET

from limn.builds import artifacts
from limn.builds.artifacts import BuildOk

from helpers import Base, needs_tex, needs_tex_files, pick, ps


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
