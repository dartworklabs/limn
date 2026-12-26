"""A restart presents the pages last published for the same document, and never a previous manuscript's under a
reused document key."""

import contextlib
import io
import itertools
import json
import os
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

from hypothesis import given, strategies as st

from limn.builds import cold_recipe, document_store, latexmk_service, source_parse
from limn.builds.values import BuildBusy, BuildFailed, BuildOk, BuildSkipped, BuildUnchanged
from limn.runtime.documents import Doc
from limn.runtime.startup import StartupRefused

from helpers import ApplicationFixture, Base, needs_tex, ps, req, split_resp

HEX = st.text("0123456789abcdef", min_size=32, max_size=32)


@given(st.binary(), st.binary(), HEX, HEX)
def test_a_bound_digest_names_its_registration_and_still_tells_contents_apart(registration, other, digest, edited):
    """The registration can be read back whatever the content became, and binding hides no change of either."""
    bound = source_parse.bind_registration(registration, digest)
    assert len(bound) == len(digest)
    assert source_parse.names_registration(bound, registration)
    assert source_parse.names_registration(bound, other) == (registration == other)
    again = source_parse.bind_registration(other, edited)
    assert (again == bound) == (registration == other and digest[16:] == edited[16:])


@given(st.one_of(st.none(), st.integers(), st.text(max_size=40), HEX))
def test_a_digest_that_was_never_bound_names_no_registration(value):
    """A digest from before the binding, or a damaged one, is not evidence for the document registered now."""
    assert not source_parse.names_registration(value, b"/paper\0/paper/main.tex")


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

    def shown(self):
        """The PDF and the page names a reader of the document gets now, or (None, []) when it has none."""
        code, pdf = self.get("/pdf")
        pages = [page["name"] for page in json.loads(self.get("/api/meta")[1])["pages"]]
        return (pdf if code == 200 else None), pages

    def own_tools(self):
        """Put a latexmk of this test first on PATH and give latexmk a home of its own; returns both folders."""
        tools, home = Path(self.tmp.name) / "tools", Path(self.tmp.name) / "home"
        tools.mkdir()
        home.mkdir()
        self.write_latexmk(tools)
        env = {"PATH": str(tools) + os.pathsep + os.environ["PATH"], "HOME": str(home)}
        patched = patch.dict(os.environ, env)
        patched.start()
        self.addCleanup(patched.stop)
        os.environ.pop("XDG_CONFIG_HOME", None)
        return tools, home

    def write_latexmk(self, tools, release=""):
        """(Re)write the test's latexmk, which runs the real one; another release makes it another file."""
        self.real_latexmk = getattr(self, "real_latexmk", None) or shutil.which("latexmk")
        (tools / "latexmk").write_text('#!/bin/sh\n# %s\nexec "%s" "$@"\n' % (release, self.real_latexmk))
        (tools / "latexmk").chmod(0o755)

    def rewrite_cold(self, name, form):
        """Give publication `name` the cold digest an older Limn would have recorded for it: latexmk ran without
        -file-line-error then."""
        doc = ps.APP.docs[0]
        path = doc.dir / name / "recipe.json"
        recipe = json.loads(path.read_text())
        with patch.object(latexmk_service, "LATEXMK_SWITCHES", ("-synctex=1", "-interaction=nonstopmode")):
            recipe["cold"] = getattr(cold_recipe.cold_digests(doc, recipe["styles"], None), form)
        path.write_text(json.dumps(recipe))

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_a_changed_toolchain_keeps_the_documents_pages_while_and_after_it_rebuilds(self):
        """Another latexmk, an edited rc file and a PATH without TeX leave the document the same one: its pages stay
        on screen before the build that follows, when it fails, over a second restart, and until one succeeds."""
        tools, home = self.own_tools()
        main = self.src / "First" / "main.tex"
        written = main.read_text()

        def another_latexmk():
            """An update of TeX Live in place."""
            self.write_latexmk(tools, "another release")

        def edited_rc():
            """The person's own latexmkrc."""
            (home / ".latexmkrc").write_text("$max_repeat = 6;\n")

        def no_tex():
            """A server started from a shell that does not know TeX."""
            os.environ["PATH"] = str(home)

        for change in (another_latexmk, edited_rc, no_tex):
            for no_build in (False, True):
                with self.subTest(change=change.__name__, no_build=no_build), patch.dict(os.environ):
                    self.write_latexmk(tools)
                    (home / ".latexmkrc").unlink(missing_ok=True)
                    main.write_text(written)
                    self.start("First", no_build=False)
                    before = self.shown()
                    self.assertTrue(before[0] and before[1])
                    change()
                    main.write_text("\\end\n")
                    with patch.object(ps.APP.build_requests, "build_all", return_value=BuildBusy()):
                        self.assertIsInstance(self.start("First", no_build=no_build), BuildBusy)
                        self.assertEqual(self.shown(), before)
                    for _restart in range(2):
                        self.assertIsInstance(self.start("First", no_build=no_build), BuildFailed)
                        self.assertEqual(self.shown(), before)
                        self.assertEqual(json.loads(self.get("/api/build")[1])["state"], "fail")
        self.write_latexmk(tools, "a third release")
        main.write_text(written.replace("First", "Mended"))
        self.assertIsInstance(self.start("First"), BuildOk)
        self.assertNotEqual(self.shown()[0], before[0])
        self.assertIsInstance(self.start("First"), BuildSkipped)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_a_replacement_stays_withheld_when_the_toolchain_changed_as_well(self):
        """A tool that changed explains a differing recipe, not another path: the first PDF is not the replacement's."""
        tools, _home = self.own_tools()
        self.assertIsInstance(self.start("First"), BuildOk)
        first = self.shown()
        self.write_latexmk(tools, "another release")
        (self.src / "Other" / "main.tex").write_text("\\end\n")
        self.assertIsInstance(self.start("Other"), BuildFailed)
        self.assertEqual(self.shown(), (None, []))
        (self.src / "First" / "main.tex").write_text("\\end\n")
        self.assertIsInstance(self.start("First"), BuildFailed)
        self.assertEqual(self.shown(), first)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_a_recipe_from_before_the_binding_is_matched_whole_or_not_at_all(self):
        """A document unchanged over an upgrade keeps its pages while it is built anew, and from that restart on
        whatever the tools become. With a tool changed by then, nothing in the old recipe says whether the path is the
        same: withheld."""
        tools, _home = self.own_tools()
        result = self.start("First")
        self.assertIsInstance(result, BuildOk)
        before = self.shown()
        for form in ("pathless", "mixed"):
            with self.subTest(form=form):
                self.write_latexmk(tools)
                self.rewrite_cold(result.build, form)
                with patch.object(ps.APP.build_requests, "build_all", return_value=BuildBusy()):
                    self.assertIsInstance(self.start("First"), BuildBusy)
                    self.assertEqual(self.shown(), before)
                    self.write_latexmk(tools, "another release")
                    self.start("First")
                self.assertEqual(self.shown(), before)
        self.write_latexmk(tools)
        self.rewrite_cold(result.build, "mixed")
        (self.src / "First" / "main.tex").write_text("\\end\n")
        self.assertIsInstance(self.start("First"), BuildFailed)
        self.assertEqual(self.shown(), before)
        (self.src / "Other" / "main.tex").write_text("\\end\n")
        self.assertIsInstance(self.start("Other"), BuildFailed)
        self.assertEqual(self.shown(), (None, []))
        self.rewrite_cold(result.build, "mixed")
        self.write_latexmk(tools, "another release")
        self.assertIsInstance(self.start("First"), BuildFailed)
        self.assertEqual(self.shown(), (None, []))

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_pages_of_an_older_recipe_are_shown_and_built_once_with_the_switches_of_now(self):
        """A document unchanged since an older Limn keeps its pages on screen while the start builds it anew, with
        --no-build too, since latexmk runs with other switches now; the start after that has nothing to build."""
        result = self.start("First")
        self.assertIsInstance(result, BuildOk)
        for form, no_build in itertools.product(("pathless", "mixed"), (False, True)):
            with self.subTest(form=form, no_build=no_build):
                before = self.shown()
                self.rewrite_cold(document_store.published_pages(ps.APP.docs[0]).name, form)
                with patch.object(ps.APP.build_requests, "build_all", return_value=BuildBusy()):
                    self.assertIsInstance(self.start("First", no_build=no_build), BuildBusy)
                self.assertEqual(self.shown(), before)
                self.assertIsInstance(self.start("First", no_build=no_build), BuildOk)
                nothing_to_build = BuildSkipped if no_build else BuildUnchanged
                self.assertIsInstance(self.start("First", no_build=no_build), nothing_to_build)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_a_recipe_that_cannot_be_rewritten_leaves_the_pages_on_screen(self):
        """Restating an old digest is for the next restart; text the file cannot take only costs a warning."""
        result = self.start("First")
        self.assertIsInstance(result, BuildOk)
        before = self.shown()
        self.rewrite_cold(result.build, "mixed")
        path = ps.APP.docs[0].dir / result.build / "recipe.json"
        path.write_text(json.dumps(json.loads(path.read_text()) | {"note": "\ud800"}))
        old = path.read_bytes()
        with patch.object(ps.APP.build_requests, "build_all", return_value=BuildBusy()):
            self.start("First")
        self.assertEqual(self.shown(), before)
        self.assertEqual(path.read_bytes(), old)

    @needs_tex("latexmk", "pdftoppm", "pdfinfo")
    def test_a_run_of_one_document_starts_on_its_last_pages_when_the_startup_build_fails(self):
        """A run without --doc waits for its startup build. Its failure is a build state beside the pages of the same
        document, with --no-build or without; only a document with nothing to show refuses the start."""
        tools, _home = self.own_tools()

        def prepare(no_build):
            """What the startup of a fresh run answers, its state and its PDF; its watches are stopped again. What it
            wrote to standard error is left in self.warned."""
            fresh = ApplicationFixture(ps.APP.C, ps.new_runtime(ps.APP.RT.viewer))
            try:
                with contextlib.redirect_stderr(io.StringIO()) as errors:
                    refusal = fresh.prepare(None, no_build)
            finally:
                fresh.RT.stop(timeout=10)
            self.warned = errors.getvalue()
            ps.APP.set_docs(list(fresh.docs))
            code, _, body = split_resp(self.talk(req("GET", "/pdf")))
            state = json.loads(split_resp(self.talk(req("GET", "/api/build")))[2])["state"]
            return refusal, state, body if code == 200 else None

        self.main.write_text((self.src / "First" / "main.tex").read_text())
        refusal, state, original = prepare(False)
        self.assertEqual((refusal, state), (None, "ok"))
        self.assertTrue(original)
        self.main.write_text("\\end\n")
        self.assertEqual(prepare(True), (None, "ok", original))
        warning = "warning: the startup build failed; showing the pages of the last build\n"
        self.assertNotIn(warning, self.warned)
        self.write_latexmk(tools, "another release")
        for no_build in (True, False):
            with self.subTest(no_build=no_build):
                self.assertEqual(prepare(no_build), (None, "fail", original))
                self.assertIn(warning, self.warned)
                self.assertIn("latexmk", self.warned.partition(warning)[2])
        recipe = document_store.published_pages(ps.APP.docs[0]) / "recipe.json"
        recipe.write_text(json.dumps(json.loads(recipe.read_text()) | {"cold": "0" * 32}))
        refusal, state, shown = prepare(True)
        self.assertIsInstance(refusal, StartupRefused)
        self.assertEqual((state, shown), ("fail", None))
        self.assertNotIn(warning, self.warned)
        # Pages in the unversioned folder name no manuscript, so they may be another one's: they carry no start.
        published = document_store.published_pages(ps.APP.docs[0])
        state_dir = ps.APP.docs[0].dir
        published.rename(state_dir / "pages")
        for name in ("pages.cur", "builds.json"):
            (state_dir / name).unlink()
        self.assertIsInstance(prepare(False)[0], StartupRefused)
        self.assertNotIn(warning, self.warned)
