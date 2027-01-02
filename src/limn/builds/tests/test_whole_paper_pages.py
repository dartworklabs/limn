"""Page images an older Limn drew of a cropped page - its whole paper, not the part a viewer shows - are drawn again
once, at the first start of a Limn that draws the crop. Coordinates are measured on the crop, so on such an image every
drag and mark would be off by what is cut off, for as long as the document itself does not change. The same documents
show what a start with another --dpi does to the images there are.

Run: uv run pytest -q src/limn/builds/tests/test_whole_paper_pages.py
"""

import subprocess
from pathlib import Path

from limn.builds import document_store, page_folder_store
from limn.builds.values import BuildOk, BuildSkipped, BuildUnchanged
from limn.runtime.documents import Doc

from helpers import MINI_PDF, Base, figure_map, map_bytes, needs_tex, ps, set_config

CROP = "/CropBox [20 30 220 130]"  # of a page 300 pt wide and 200 pt high
TEX = r"""\documentclass{article}
\pdfpagewidth=300bp \pdfpageheight=200bp
\pdfpagesattr{%s}
\begin{document}Printed.\end{document}
"""


def cropped(pdf: bytes, crop: str) -> bytes:
    """MINI_PDF's bytes with a page 300 pt wide and 200 pt high that has these attributes. Its cross-reference table no
    longer fits, and Poppler rebuilds it."""
    head, mark, rest = pdf.partition(b"/MediaBox")
    assert mark
    return head + b"/MediaBox [0 0 300 200] " + crop.encode() + b" " + rest[rest.index(b"]") + 1 :]


class WholePaperPages(Base):
    """Start a document over its own state folder, again and again, as restarts of the server do."""

    def tearDown(self):
        """Back to the single document before the fixture removes the manuscript."""
        ps.APP.set_docs(None)
        super().tearDown()

    def documents(self, crop: str) -> dict[str, Doc]:
        """A LaTeX document, a view-only PDF, a figure document and one with a build command that writes the same pair
        again, all of one page with these page attributes."""
        for name in ("tex", "pdf", "fig", "cmd"):
            (self.src / name).mkdir()
        (self.src / "tex/main.tex").write_text(TEX % crop, encoding="utf-8")
        page = cropped(MINI_PDF, crop)
        (self.src / "pdf/paper.pdf").write_bytes(page)
        for name in ("fig", "cmd"):
            (self.src / name / "figures.pdf").write_bytes(page)
            (self.src / name / "figures.limnmap.json").write_bytes(map_bytes(figure_map(page)))
        command = self.src / "cmd/build.sh"
        command.write_text("#!/bin/sh\ntouch figures.pdf figures.limnmap.json\n", encoding="utf-8")
        command.chmod(0o755)
        paths = ps.APP.C.paths
        return {
            "tex": Doc("tex", "T", "tex", self.src / "tex", self.src / "tex/main.tex", paths=paths),
            "pdf": Doc("pdf", "P", "pdf", self.src / "pdf", self.src / "pdf/paper.pdf", paths=paths),
            "fig": Doc("fig", "F", "figure", self.src / "fig", self.src / "fig/figures.limnmap.json", paths=paths),
            "cmd": Doc(
                "cmd",
                "C",
                "figure",
                self.src / "cmd",
                self.src / "cmd/figures.limnmap.json",
                paths=paths,
                build_command=Path("cmd/build.sh"),
            ),
        }

    def start(self, doc: Doc, no_build: bool):
        """A start of the server for doc, its startup build waited for."""
        ps.APP.set_docs([doc])
        return ps.APP.build_requests.init_doc(doc, no_build=no_build, wait=True)

    def size(self, doc: Doc) -> tuple[int, int]:
        """The page on screen in whole points."""
        page = page_folder_store.page_list(document_store.cur_pages(doc), ps.APP.C.dpi)[0]
        return round(page["pt_w"]), round(page["pt_h"])

    def draw_as_before(self, doc: Doc, whole: tuple[int, int] = (300, 200)) -> None:
        """Put the image Limn drew up to 0.5.2 in the page folder: the whole paper, that large."""
        folder = document_store.cur_pages(doc)
        command = ["pdftoppm", "-r", str(ps.APP.C.dpi), "-png", "-singlefile", str(folder / doc.pdf_name)]
        subprocess.run([*command, str(folder / "page-1")], check=True, timeout=60)
        self.assertEqual(self.size(doc), whole)

    @needs_tex("latexmk", "pdflatex", "pdftoppm", "pdfinfo")
    def test_a_cropped_page_drawn_whole_is_drawn_again_at_the_next_start_and_only_then(self):
        """Nothing else says the image is old: the document did not change, so a rebuild would find it unchanged and a
        watch would look away. --no-build does not leave the wrong image either. The PDF is the one there was: the page
        is drawn again, not typeset again."""
        for name, doc in self.documents(CROP).items():
            self.start(doc, no_build=False)
            for no_build in (False, True):
                with self.subTest(name, no_build=no_build):
                    self.assertEqual(self.size(doc), (200, 100))
                    self.draw_as_before(doc)
                    before = document_store.cur_pages(doc)
                    pdf = (before / doc.pdf_name).read_bytes()
                    self.assertIsInstance(self.start(doc, no_build), BuildOk)
                    after = document_store.cur_pages(doc)
                    self.assertNotEqual(after, before)
                    self.assertEqual(self.size(doc), (200, 100))
                    self.assertEqual((after / doc.pdf_name).read_bytes(), pdf)
                    for again in (True, False):
                        self.assertIsInstance(self.start(doc, again), BuildSkipped | BuildUnchanged)
                    self.assertEqual(document_store.cur_pages(doc), after)

    @needs_tex("latexmk", "pdflatex", "pdftoppm", "pdfinfo")
    def test_a_start_at_another_dpi_keeps_the_size_of_a_page(self):
        """Drags and marks are measured in the points of a page, which do not depend on how fine its image is. Without a
        build of its own a LaTeX document keeps the images it has; every other one is drawn at the new dpi."""
        for name, doc in self.documents("").items():
            for dpi, no_build, width in ((150, False, 625), (100, False, 417), (150, True, 625), (100, True, 417)):
                with self.subTest(name, dpi=dpi, no_build=no_build):
                    set_config(dpi=dpi)
                    self.start(doc, no_build)
                    self.assertEqual(self.size(doc), (300, 200))
                    kept = name == "tex" and no_build
                    drawn, _ = page_folder_store.png_size(document_store.cur_pages(doc) / "page-1.png")
                    self.assertEqual(drawn, 417 if kept else width)

    @needs_tex("latexmk", "pdflatex", "pdftoppm", "pdfinfo")
    def test_a_cropped_page_drawn_whole_is_told_at_another_dpi_too(self):
        """The image is compared with the paper at the resolution it was drawn at, not at this start's."""
        doc = self.documents(CROP)["tex"]
        self.start(doc, no_build=False)
        self.draw_as_before(doc)
        set_config(dpi=100)
        self.assertIsInstance(self.start(doc, no_build=True), BuildOk)
        self.assertEqual(self.size(doc), (200, 100))

    @needs_tex("pdftoppm", "pdfinfo")
    def test_a_turned_page_drawn_whole_is_drawn_again(self):
        """On a page turned by a quarter the image is as wide as the paper is high."""
        doc = self.documents(CROP + " /Rotate 90")["pdf"]
        self.start(doc, no_build=True)
        self.draw_as_before(doc, (200, 300))
        self.assertIsInstance(self.start(doc, no_build=True), BuildOk)
        self.assertEqual(self.size(doc), (100, 200))

    def assert_left_alone(self, attributes: str) -> None:
        """Every document of a page with these attributes keeps its images, and what was recorded of them, over
        restarts with --no-build and without."""
        for name, doc in self.documents(attributes).items():
            with self.subTest(name):
                self.start(doc, no_build=False)
                before = document_store.cur_pages(doc)
                recorded = [f for f in (before / "recipe.json", doc.dir / "pdf_sig.txt") if f.exists()]
                kept = [f.read_bytes() for f in recorded]
                self.assertTrue(recorded)
                self.assertIsInstance(self.start(doc, no_build=True), BuildSkipped)
                self.assertEqual([f.read_bytes() for f in recorded], kept)
                self.assertIsInstance(self.start(doc, no_build=False), BuildSkipped | BuildUnchanged)
                self.assertEqual(document_store.cur_pages(doc), before)
                self.assertEqual(self.size(doc), (300, 200))

    @needs_tex("latexmk", "pdflatex", "pdftoppm", "pdfinfo")
    def test_a_page_that_is_not_cropped_is_left_alone(self):
        """An upgrade makes no ordinary document build or draw again."""
        self.assert_left_alone("")

    @needs_tex("latexmk", "pdflatex", "pdftoppm", "pdfinfo")
    def test_a_page_whose_crop_has_no_area_is_left_alone(self):
        """Its whole paper is what a viewer shows, so the image an older Limn drew is right."""
        self.assert_left_alone("/CropBox [400 400 500 500]")

    @needs_tex("latexmk", "pdflatex", "pdftoppm", "pdfinfo")
    def test_a_crop_smaller_than_a_pixel_is_left_alone(self):
        """The image of the crop and that of the whole paper have one size, so drawing again would change nothing and
        would be due at every start."""
        self.assert_left_alone("/CropBox [0 0 299.8 199.8]")
