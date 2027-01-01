"""What the server itself reads of a manuscript, on this machine and as this account: no link leads it out of the paper.

A sealed run keeps the paper's code in a container. The server still reads files of the checkout for the build, and a
repository may hold links to anything. Here each place that reads one meets a link, to a file or to a folder on the way, that
leads to another paper. Of a comparison between commits see test_revision_snapshot_uses_git_and_rejects_symlinks.

Run: uv run pytest -q src/limn/builds/tests/test_sealed_reads.py
"""

import os
import shutil
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

from limn.builds import figure, mapped_build
from limn.builds.compiler_run import CompilerFailed, CompilerRun
from limn.builds.source_scan_queries import ScannedSource
from limn.platform import files as files_module
from limn.runtime.documents import Doc

from helpers import MINI_PDF, Base, blank_png, figure_map, map_bytes, ps, req, split_resp

OTHERS_WORDS = "a sentence of another paper"


class LinkedOut(Base):
    """A run of one paper, and another paper beside its manuscript folder."""

    def setUp(self):
        """The other paper has one file of each kind that a build reads."""
        super().setUp()
        self.other = self.src.parent / "other"
        (self.other / "out").mkdir(parents=True)
        (self.other / "data.txt").write_text(OTHERS_WORDS, encoding="utf-8")
        (self.other / "plot.png").write_bytes(blank_png(3, 2))
        (self.other / "out" / "all.pdf").write_bytes(MINI_PDF)
        (self.other / "out" / "all.json").write_bytes(map_bytes(figure_map(MINI_PDF) | {"pdf": "all.pdf"}))

    def links(self, name: str) -> list[str]:
        """Names in the paper that lead to the file `name` of the other one: straight, by a folder, by a chain and by a
        folder that is a link inside the paper."""
        suffix = Path(name).suffix
        (self.src / ("straight" + suffix)).symlink_to(self.other / name)
        (self.src / "folder").symlink_to("../other", target_is_directory=True)
        (self.src / ("chain" + suffix)).symlink_to("straight" + suffix)
        (self.src / "real").mkdir()
        (self.src / "real" / ("deep" + suffix)).symlink_to(self.other / name)
        (self.src / "same").symlink_to("real", target_is_directory=True)
        return ["straight" + suffix, "folder/" + name, "chain" + suffix, "real/deep" + suffix, "same/deep" + suffix]

    def asset(self, name: str) -> tuple[int, bytes]:
        """The answer of GET /api/asset for one image of the paper."""
        code, _, body = split_resp(self.talk(req("GET", "/api/asset?path=" + urllib.parse.quote(name, safe=""))))
        return code, body

    def test_an_image_of_another_paper_is_not_sent(self):
        """A Markdown document may name any image of its tree; one that a link leads out to is none."""
        image = blank_png(3, 2)
        (self.src / "own.png").write_bytes(image)
        (self.src / "alias.png").symlink_to("own.png")
        for name in ("own.png", "alias.png"):
            self.assertEqual(self.asset(name), (200, image), name)
        for name in self.links("plot.png"):
            code, body = self.asset(name)
            self.assertIn(code, (400, 403, 404), name)
            self.assertNotIn(image, body)

    def snapshot(self, kind: str, main: str) -> dict[str, bytes]:
        """What the compiler of a document that writes a line map (Typst, HWP, Word) gets to see."""
        seen: dict[str, bytes] = {}

        def compiler(out: Path, root: Path, _scan: dict[str, ScannedSource]) -> CompilerRun:
            """Keep the content of everything in the snapshot, links followed."""
            for at, _, names in os.walk(root, followlinks=True):
                for name in names:
                    path = Path(at, name)
                    seen[path.relative_to(root).as_posix()] = path.read_bytes()
            return CompilerRun("", CompilerFailed("seen enough"))

        doc = Doc("paper", "", kind, self.src, self.src / main, paths=ps.APP.C.paths)
        ps.APP.set_docs([ps.APP.docs[0], doc])
        mapped_build.compile_mapped(doc, ps.APP.build_requests.config(), None, lambda _: None, kind, compiler)
        return seen

    def test_the_typst_compiler_sees_no_file_of_another_paper(self):
        """Typst reads any file below its root by name, and its root is this snapshot."""
        (self.src / "paper.typ").write_text('#read("straight.txt")', encoding="utf-8")
        (self.src / "own.txt").write_text("own", encoding="utf-8")
        self.links("data.txt")
        seen = self.snapshot("typst", "paper.typ")
        self.assertEqual(seen["own.txt"], b"own")
        self.assertNotIn(OTHERS_WORDS.encode(), b"".join(seen.values()))

    def test_a_word_document_or_a_font_of_another_paper_is_not_drawn(self):
        """The fonts beside a document are read for it; the folder or one of them may be a link."""
        (self.src / "a.docx").write_bytes(b"own")
        (self.other / "x.ttf").write_text(OTHERS_WORDS, encoding="utf-8")
        (self.src / "fonts").mkdir()
        (self.src / "fonts" / "x.ttf").symlink_to(self.other / "x.ttf")
        self.assertEqual(self.snapshot("word", "a.docx"), {"a.docx": b"own"})
        shutil.rmtree(self.src / "fonts")
        (self.src / "fonts").symlink_to(self.other, target_is_directory=True)
        self.assertEqual(
            self.snapshot("word", "a.docx"), {}, "the build goes on without saying that the fonts are gone"
        )
        (self.src / "a.docx").unlink()
        (self.src / "a.docx").symlink_to(self.other / "data.txt")
        self.assertEqual(self.snapshot("word", "a.docx"), {})

    def figure(self) -> Doc:
        """A figure document figs/out/all.json with its PDF, which can be imported."""
        figs = self.src / "figs"
        shutil.copytree(self.other, figs)
        return Doc("fig", "", "figure", figs, figs / "out" / "all.json", paths=ps.APP.C.paths)

    def test_figures_of_another_paper_are_not_imported(self):
        """A pull puts a link in the place of the folder of the figures, or of one on the way to the map: what it leads
        to has a map and a PDF that agree."""
        doc = self.figure()
        self.assertIsInstance(figure.read_figure_import(doc), figure.FigureImport)
        for place, target in ((self.src / "figs" / "out", self.other / "out"), (self.src / "figs", self.other)):
            with self.subTest(link=place.name):
                shutil.rmtree(place)
                place.symlink_to(target, target_is_directory=True)
                self.assertEqual(figure.read_figure_import(doc).reason, "map_missing")
                self.assertIsNone(figure.watch_signature(doc, figure.MapLooks()))
                place.unlink()

    def test_figures_in_a_folder_that_is_a_link_inside_the_paper_are_imported(self):
        """Such a link leads to the paper's own files."""
        doc = self.figure()
        os.rename(self.src / "figs" / "out", self.src / "made")
        (self.src / "figs" / "out").symlink_to("../made", target_is_directory=True)
        (self.src / "made" / "all.pdf").rename(self.src / "figs" / "all.pdf")
        (self.src / "made" / "all.pdf").symlink_to("../figs/all.pdf")
        self.assertIsInstance(figure.read_figure_import(doc), figure.FigureImport)

    def test_a_figure_swapped_for_another_papers_after_it_was_checked_is_not_read(self):
        """The folder of the PDF becomes a link between the look at where the map's PDF lies and the opening of it."""
        doc = self.figure()
        real = files_module.opened_below

        def late(root: Path, path: Path):
            """Put the link there right before the PDF is opened."""
            if path.suffix == ".pdf":
                shutil.rmtree(self.src / "figs" / "out")
                (self.src / "figs" / "out").symlink_to(self.other / "out", target_is_directory=True)
            return real(root, path)

        with mock.patch.object(figure, "opened_below", late):
            self.assertEqual(figure.read_figure_import(doc).reason, "pdf_missing")


if __name__ == "__main__":
    unittest.main()
