"""A restart must not present a previous manuscript's pages under a reused document key."""

import json
import os
import subprocess

from limn.builds.values import BuildFailed, BuildOk, BuildSkipped
from limn.runtime.documents import Doc

from helpers import Base, needs_tex, ps, req, split_resp


class StartupPublication(Base):
    """Re-register a document against the same state folder and read the publication through HTTP."""

    def setUp(self):
        """Both main files predate the build and have identical sizes and mtimes."""
        super().setUp()
        for name in ("First", "Other"):
            main = self.src / name / "main.tex"
            main.parent.mkdir()
            main.write_text(r"\documentclass{article}\begin{document}" + name + r"\end{document}" + "\n")
            os.utime(main, (1_700_000_000, 1_700_000_000))

    def start(self, folder, *, shared_root=False, no_build=True):
        """Initialize a fresh document over its persisted pages, waiting for any startup build."""
        root = self.src / folder
        doc = Doc("answer", "Answer", "tex", self.src if shared_root else root, root / "main.tex", paths=ps.APP.C.paths)
        ps.APP.set_docs([doc])
        return ps.APP.build_requests.init_doc(doc, no_build=no_build, wait=True)

    def get(self, path):
        """Read the current document without selecting a historical build by name."""
        code, _, body = split_resp(self.talk(req("GET", path + "?doc=answer")))
        return code, body

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext")
    def test_same_filename_in_another_folder_gets_its_own_pdf(self):
        """Equal names, timestamps and sizes must not conceal a switch of root or entry file."""
        for shared in (False, True):
            with self.subTest(shared_root=shared):
                self.assertIsInstance(self.start("First", shared_root=shared), BuildOk)
                self.assertIsInstance(self.start("First", shared_root=shared), BuildSkipped)
                self.start("Other", shared_root=shared)
                code, pdf = self.get("/pdf")
                self.assertEqual(code, 200)
                text = subprocess.check_output(["pdftotext", "-", "-"], input=pdf)
                self.assertIn(b"Other", text)
                self.assertNotIn(b"First", text)
                self.assertIsInstance(self.start("Other", shared_root=shared), BuildSkipped)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_a_failed_replacement_never_presents_the_first_documents_pages(self):
        """A failed startup and a retry must both leave the replacement with no current PDF or images."""
        self.assertIsInstance(self.start("First"), BuildOk)
        (self.src / "Other" / "main.tex").write_text("\\end\n")
        for no_build in (False, True):
            with self.subTest(no_build=no_build):
                self.assertIsInstance(self.start("Other", no_build=no_build), BuildFailed)
                self.assertEqual(self.get("/pdf")[0], 404)
                self.assertEqual(json.loads(self.get("/api/meta")[1])["pages"], [])

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_identical_trees_at_different_paths_do_not_share_a_publication(self):
        """The root is an input even when the source bytes match and the warm compiler could skip."""
        (self.src / "Other" / "main.tex").write_bytes((self.src / "First" / "main.tex").read_bytes())
        first = self.start("First")
        self.assertIsInstance(first, BuildOk)
        second = self.start("Other")
        self.assertIsInstance(second, BuildOk)
        self.assertNotEqual(first.build, second.build)
        (self.src / "Other" / "main.tex").write_text("\\end\n")
        self.assertIsInstance(self.start("Other"), BuildSkipped)
        self.assertEqual(self.get("/pdf")[0], 200)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_a_warm_copy_cannot_stand_in_for_a_missing_publication(self):
        """A PDF in the mutable build folder cannot satisfy a request for the PDF published with the pages."""
        result = self.start("First")
        self.assertIsInstance(result, BuildOk)
        doc = ps.APP.docs[0]
        (doc.dir / result.build / doc.pdf_name).unlink()
        self.assertIsInstance(self.start("First"), BuildOk)
        self.assertEqual(self.get("/pdf")[0], 200)
