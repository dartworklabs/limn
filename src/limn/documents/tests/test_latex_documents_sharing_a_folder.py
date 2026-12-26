"""Two LaTeX documents whose main files share one folder: a paper written in Korean and in English, one tab each.

docs/handbook/domain.md §여러 문서, build-sync.md §원고 변화 감지, api.md §문서 매개변수 (`doc=`): a file belongs to the
document whose main file it is, or whose build on screen read it. So a request that names only a file goes to that
document, an edit of one language's main file does not make the other language's document stale, and one tab's
history does not list a commit that changed only the other's main file. A file both builds read (the bibliography, a
shared preamble) and a file no build has read yet stay every document's.

The documents come from serve_documents.make_docs and the requests go through the handler, so the rule is exercised
through the production wiring. No test needs a TeX installation: a build is put on screen as a finished build leaves
it, with the latexmk recorder file (.fls) that says what it read.

Run: uv run pytest -q src/limn/documents/tests/test_latex_documents_sharing_a_folder.py
"""

import json
import shutil
from pathlib import Path

from limn.administration import serve_documents
from limn.builds import build_inputs_queries, source_list_queries, source_mtime_store, source_scan_queries
from limn.builds.queries import document_build_queries
from limn.documents import reads as meta
from limn.platform.git import run_git
from limn.runtime.documents import Doc

from helpers import ps
from helpers_access import AccessBase
from helpers_figure import (
    BUILD1,
    BUILD2,
    age_tree,
    make_figure_set_docs,
    rewrite_ahead,
    write_build,
    write_figure_set_tree,
)

BUILDS = document_build_queries()
FOLDER = "manuscript/1st"
KR, EN, BIB = FOLDER + "/paper_kr.tex", FOLDER + "/paper_en.tex", FOLDER + "/references.bib"
PREAMBLE, INTRO_EN = FOLDER + "/preamble.tex", FOLDER + "/sections/intro_en.tex"
SPECS = ["ms=본문(한글):manuscript::1st/paper_kr.tex", "en=본문(영어):manuscript::1st/paper_en.tex"]
BODY = "\\documentclass{article}\n\\begin{document}\n%s\n\\end{document}\n"


def fls_reading(*names: str) -> str:
    """The text of a latexmk recorder file whose pdflatex run, in the main file's folder, opened the files `names` of
    that folder after one TeX Live file."""
    return "PWD /build/1st\nINPUT /usr/share/texlive/article.cls\n" + "".join("INPUT ./%s\n" % n for n in names)


class Fixture(AccessBase):
    """ms (paper_kr.tex) and en (paper_en.tex) served from one folder with a bibliography, a preamble and an English
    section file beside them; every file aged, so what a test rewrites ahead is newer than a build baseline."""

    def setUp(self):
        """Write the tree, serve the two documents the way startup makes them, and age every file."""
        super().setUp()
        for rel, text in (
            (KR, BODY % "한글 본문"),
            (EN, BODY % "English body"),
            (BIB, "@misc{a, title={A}}\n"),
            (PREAMBLE, "\\relax\n"),
            (INTRO_EN, "Introduction.\n"),
        ):
            path = self.src / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        docs = serve_documents.make_docs(SPECS, self.src, ps.APP.C.paths)
        assert isinstance(docs, list), docs
        self.ms, self.en = docs
        ps.APP.set_docs(docs)
        self.addCleanup(ps.APP.set_docs, None)
        self.state = ps.APP.C.state
        age_tree(self.src)

    def on_screen(self, doc: Doc, *read: str, name: str = BUILD1) -> None:
        """Put build `name` of doc on screen as a finished build leaves it, its recorder file listing its own main file
        and the files `read` of the main file's folder, with the baseline measured now."""
        pages = write_build(doc, name, None)
        (pages / (doc.main.stem + ".fls")).write_text(fls_reading(doc.main.name, *read), encoding="utf-8")
        source_mtime_store.expire_src_mtime(doc)
        source_mtime_store.write_built_src_mtime(doc, self.state)

    def both_on_screen(self) -> None:
        """Both documents built: each read its own main file and the preamble, and en its section file too."""
        self.on_screen(self.ms, "preamble.tex")
        self.on_screen(self.en, "preamble.tex", "sections/intro_en.tex")

    def stale(self) -> dict[str, bool]:
        """stale_build of each document as GET /api/docs answers it, with the 2 second memo expired."""
        for doc in ps.APP.docs:
            doc.mcache[2] = 0.0
        briefs = meta.docs_payload(ps.APP.docs, {}, 0, self.state, BUILDS)["docs"]
        return {b["key"]: b["stale_build"] for b in briefs}

    def sources(self, doc: Doc) -> list[str]:
        """The files of doc's source list, as src_mtime and the fingerprint read it against the build on screen."""
        reads = build_inputs_queries.build_inputs(doc)
        return [rel for rel, _ in source_list_queries.iter_sources(doc, doc.src, self.state, reads)]


class FileOnlyRequests(Fixture):
    """A request that names a file and no document (an agent's curl) goes to the document the file belongs to."""

    def pin_doc(self, rel: str) -> str:
        """The document POST /api/pin stores a pin on lines 1-1 of rel under, sent without `doc`."""
        code, body = self.call("POST", "/api/pin", {"file": rel, "lo": 1, "hi": 1, "page": 1, "note": "n"})
        self.assertEqual(code, 200, body)
        return self.pin(body["id"])["doc"]

    def test_a_main_file_goes_to_its_own_document_before_any_build(self):
        """paper_en.tex is the main file of en, listed second: the pin is en's, and paper_kr.tex's is ms's - with no
        build of either document on screen."""
        self.assertEqual((self.pin_doc(EN), self.pin_doc(KR)), ("en", "ms"))

    def test_a_main_file_named_by_its_absolute_path_goes_to_its_own_document(self):
        """The absolute path of paper_en.tex is the same file as its path below the manuscript."""
        self.assertEqual(self.pin_doc(str(self.src / EN)), "en")

    def test_a_file_only_one_build_read_goes_to_that_document(self):
        """sections/intro_en.tex was read by en's build on screen and not by ms's: the pin is en's."""
        self.both_on_screen()
        self.assertEqual(self.pin_doc(INTRO_EN), "en")

    def test_a_file_of_any_suffix_only_one_build_read_goes_to_that_document(self):
        """A TikZ picture, a data table and a package file \\input only by en's build are en's, as a .tex would be:
        what a build read is every file its recorder file lists, not only the files of a source list."""
        for name in ("plot.tikz", "table.csv", "macros.def"):
            (self.src / FOLDER / name).write_text("line\n", encoding="utf-8")
        self.on_screen(self.ms, "preamble.tex")
        self.on_screen(self.en, "plot.tikz", "table.csv", "macros.def")
        got = [self.pin_doc(FOLDER + "/" + name) for name in ("plot.tikz", "table.csv", "macros.def")]
        self.assertEqual(got, ["en", "en", "en"])

    def test_a_file_both_builds_read_goes_to_the_first_document(self):
        """preamble.tex was read by both builds: the first listed document takes it, as before."""
        self.both_on_screen()
        self.assertEqual(self.pin_doc(PREAMBLE), "ms")

    def test_a_file_no_build_read_goes_to_the_first_document(self):
        """Before any build, and for a file neither recorder file lists, the first listed document takes the file."""
        self.assertEqual(self.pin_doc(INTRO_EN), "ms")
        self.on_screen(self.ms)
        self.on_screen(self.en)
        self.assertEqual(self.pin_doc(INTRO_EN), "ms")

    def test_the_build_on_screen_is_the_one_asked(self):
        """en's first build read the section file and its second does not: with the second on screen the file is no
        longer en's alone."""
        self.on_screen(self.ms)
        self.on_screen(self.en, "sections/intro_en.tex")
        self.assertEqual(self.pin_doc(INTRO_EN), "en")
        self.on_screen(self.en, name=BUILD2)
        self.assertEqual(self.pin_doc(INTRO_EN), "ms")

    def test_a_request_that_names_its_document_is_not_rerouted(self):
        """`doc` wins over the file: a pin sent with doc=ms on paper_en.tex stays ms's."""
        body = {"doc": "ms", "file": EN, "lo": 1, "hi": 1, "page": 1, "note": "n"}
        code, out = self.call("POST", "/api/pin", body)
        self.assertEqual(code, 200, out)
        self.assertEqual(self.pin(out["id"])["doc"], "ms")


class EditsOfOneLanguage(Fixture):
    """An edit of one document's main file makes that document stale and leaves the other current."""

    def test_the_other_documents_main_file_is_not_a_source(self):
        """Each document's source list holds its own main file, not the other's, and both hold the shared files."""
        self.both_on_screen()
        shared = [BIB, PREAMBLE, INTRO_EN]
        self.assertEqual(self.sources(self.ms), sorted(p.removeprefix("manuscript/") for p in [KR, *shared]))
        self.assertEqual(self.sources(self.en), sorted(p.removeprefix("manuscript/") for p in [EN, *shared]))

    def test_an_edit_of_the_korean_main_file_leaves_the_english_document_current(self):
        """paper_kr.tex rewritten: ms is stale, en is not, and en's src_mtime and fingerprint do not move."""
        self.both_on_screen()
        self.assertEqual(self.stale(), {"ms": False, "en": False})
        before = (
            source_mtime_store.src_mtime(self.en, self.state, force=True),
            source_scan_queries.doc_fingerprint(self.en, self.state),
        )
        rewrite_ahead(self.src / KR, (BODY % "고친 한글 본문").encode())
        self.assertEqual(self.stale(), {"ms": True, "en": False})
        after = (
            source_mtime_store.src_mtime(self.en, self.state, force=True),
            source_scan_queries.doc_fingerprint(self.en, self.state),
        )
        self.assertEqual(after, before)

    def test_an_edit_of_the_english_main_file_leaves_the_korean_document_current(self):
        """The rule is the same for the document listed first."""
        self.both_on_screen()
        rewrite_ahead(self.src / EN)
        self.assertEqual(self.stale(), {"ms": False, "en": True})

    def test_the_bibliography_stales_both_documents(self):
        """references.bib is read by bibtex, which no recorder file lists: it counts for both by its suffix."""
        self.both_on_screen()
        rewrite_ahead(self.src / BIB)
        self.assertEqual(self.stale(), {"ms": True, "en": True})

    def test_a_file_both_builds_read_stales_both_documents(self):
        """preamble.tex is \\input by both main files."""
        self.both_on_screen()
        rewrite_ahead(self.src / PREAMBLE)
        self.assertEqual(self.stale(), {"ms": True, "en": True})

    def test_a_new_file_no_build_read_stales_both_documents(self):
        """A .tex made after the builds may be the next \\input of either document: both are stale."""
        self.both_on_screen()
        new = self.src / FOLDER / "sections" / "method.tex"
        new.write_text("Method.\n", encoding="utf-8")
        rewrite_ahead(new)
        self.assertEqual(self.stale(), {"ms": True, "en": True})

    def test_a_main_file_the_other_build_read_still_stales_it(self):
        """A document whose build \\input the other document's main file (a chapter served on its own tab) is stale
        when that file is edited."""
        self.on_screen(self.ms, "paper_en.tex")
        self.on_screen(self.en)
        self.assertIn("1st/paper_en.tex", self.sources(self.ms))
        rewrite_ahead(self.src / EN)
        self.assertEqual(self.stale(), {"ms": True, "en": True})

    def test_a_build_without_a_recorder_file_keeps_the_other_main_file(self):
        """Without a recorder file Limn cannot tell that en does not read paper_kr.tex: it stays a source of en, as it
        was before the rule."""
        self.on_screen(self.ms)
        write_build(self.en, BUILD1, None)
        source_mtime_store.expire_src_mtime(self.en)
        source_mtime_store.write_built_src_mtime(self.en, self.state)
        rewrite_ahead(self.src / KR)
        self.assertEqual(self.stale(), {"ms": True, "en": True})


class HistoryOfOneLanguage(Fixture):
    """Each tab's changes view lists the commits of its own manuscript."""

    def setUp(self):
        """Commit, in order: everything (initial), the Korean main file (korean), the English main file (english), the
        bibliography (bibliography) and both main files at once (both)."""
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git not available")
        self.git("init", "--quiet", "-b", "main")
        self.git("config", "user.email", "alice@example.com")
        self.git("config", "user.name", "Alice")
        self.commits = {"initial": self.commit("initial", ".")}
        for subject, rels in (("korean", [KR]), ("english", [EN]), ("bibliography", [BIB]), ("both", [KR, EN])):
            for rel in rels:
                path: Path = self.src / rel
                path.write_text(path.read_text(encoding="utf-8") + "% " + subject + "\n", encoding="utf-8")
            self.commits[subject] = self.commit(subject, *rels)
        self.both_on_screen()

    def git(self, *args: str) -> str:
        """Run a fixture git command in the manuscript folder; its stdout, stripped."""
        done = run_git(list(args), self.src, 10)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def commit(self, subject: str, *rels: str) -> str:
        """Commit rels (paths, or '.') with subject; the new commit's full id."""
        self.git("add", *rels)
        self.git("commit", "--quiet", "-m", subject)
        return self.git("rev-parse", "HEAD")

    def subjects(self, doc: str) -> list[str]:
        """The subjects of GET /api/revisions?doc=<doc>, newest first."""
        code, body = self.call("GET", "/api/revisions?doc=" + doc)
        self.assertEqual(code, 200, body)
        return [r["subject"] for r in body["revisions"]]

    def test_a_commit_of_the_other_main_file_alone_is_not_listed(self):
        """en's history leaves out the commit that changed only paper_kr.tex, and ms's the one that changed only
        paper_en.tex; a commit of the bibliography or of both main files is in both."""
        self.assertEqual(self.subjects("en"), ["both", "bibliography", "english", "initial"])
        self.assertEqual(self.subjects("ms"), ["both", "bibliography", "korean", "initial"])

    def test_the_diff_of_a_shared_commit_shows_only_the_documents_own_main_file(self):
        """The commit that changed both main files shows paper_en.tex and not paper_kr.tex on en's tab."""
        code, body = self.call("GET", "/api/revision-diff?doc=en&commit=" + self.commits["both"])
        self.assertEqual(code, 200, body)
        self.assertIn("paper_en.tex", body["diff"])
        self.assertNotIn("paper_kr.tex", body["diff"])

    def test_the_diff_between_two_commits_leaves_the_other_main_file_out(self):
        """From the first commit to the last, en's range shows paper_en.tex and references.bib and not paper_kr.tex.
        A range may start at the commit of paper_kr.tex alone - it is the first parent of one of en's commits - and
        shows no paper_kr.tex either."""
        ends = "/api/revision-diff?doc=en&commit=%s&base=%s"
        code, body = self.call("GET", ends % (self.commits["both"], self.commits["initial"]))
        self.assertEqual(code, 200, body)
        self.assertIn("paper_en.tex", body["diff"])
        self.assertIn("references.bib", body["diff"])
        self.assertNotIn("paper_kr.tex", body["diff"])
        code, body = self.call("GET", ends % (self.commits["both"], self.commits["korean"]))
        self.assertEqual(code, 200, body)
        self.assertIn("paper_en.tex", body["diff"])
        self.assertNotIn("paper_kr.tex", body["diff"])

    def test_a_pins_view_of_a_commit_follows_the_build_on_screen(self):
        """A pin of en on the line the commit of both main files added asks for that commit while en's build on screen
        read paper_kr.tex - its other changes hold paper_kr.tex's - then again after a build that does not: the second
        answer names paper_kr.tex nowhere, the pin's other changes included.
        The answer remembered for the pin is per Git path range, not per commit alone."""
        added = len((self.src / EN).read_text(encoding="utf-8").splitlines())  # the line the commit added
        pin = {"doc": "en", "file": EN, "lo": added, "hi": added, "page": 1, "note": "n"}
        code, out = self.call("POST", "/api/pin", pin)
        self.assertEqual(code, 200, out)
        url = "/api/revision-diff?doc=en&commit=%s&pin=%d" % (self.commits["both"], out["id"])
        self.on_screen(self.en, "paper_kr.tex", name=BUILD2)
        code, body = self.call("GET", url)
        self.assertEqual(code, 200, body)
        self.assertIn("paper_kr.tex", body["scope"]["other_diff"])
        self.on_screen(self.en, name=BUILD1)
        code, body = self.call("GET", url)
        self.assertEqual(code, 200, body)
        self.assertNotIn("paper_kr.tex", json.dumps(body))

    def test_a_commit_outside_the_documents_history_is_not_read(self):
        """The commit of paper_kr.tex alone is not one of en's: 404 commit_not_recent."""
        code, body = self.call("GET", "/api/revision-diff?doc=en&commit=" + self.commits["korean"])
        self.assertEqual((code, body["reason"]), (404, "commit_not_recent"))

    def test_no_comparison_pdf_is_built_for_a_commit_outside_the_documents_history(self):
        """The comparison PDF's routes refuse en the commit of paper_kr.tex alone as the list and the diff do: 404
        commit_not_recent on the build's start, its status and the PDF."""
        korean = self.commits["korean"]
        code, body = self.call("POST", "/api/revision-build?doc=en", {"commit": korean})
        self.assertEqual((code, body["reason"]), (404, "commit_not_recent"))
        for path in ("/api/revision-build", "/api/revision-pdf"):
            code, body = self.call("GET", "%s?doc=en&commit=%s" % (path, korean))
            self.assertEqual((code, body["reason"]), (404, "commit_not_recent"), path)

    def test_a_main_file_the_build_read_keeps_its_commits(self):
        """When ms's build on screen read paper_en.tex, the commits of that file are ms's history too."""
        self.on_screen(self.ms, "preamble.tex", "paper_en.tex", name=BUILD2)
        self.assertEqual(self.subjects("ms"), ["both", "bibliography", "english", "korean", "initial"])

    def test_a_build_without_a_recorder_file_keeps_the_whole_folder(self):
        """Without a recorder file nothing says en does not read paper_kr.tex: its history is the folder's, as it was
        before the rule."""
        write_build(self.en, BUILD2, None)
        self.assertEqual(self.subjects("en"), ["both", "bibliography", "english", "korean", "initial"])


class OtherLayouts(AccessBase):
    """Layouts the rule does not concern stay as they were: LaTeX documents on different build roots (beside each
    other, or one inside the other), a LaTeX document with a figure set and a view-only PDF, and one document."""

    def serve(self, specs: list[str], *rels: str) -> list[Doc]:
        """Write the files rels, serve specs the way startup makes them and age the tree; the documents."""
        for rel in rels:
            path = self.src / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(BODY % rel, encoding="utf-8")
        docs = serve_documents.make_docs(specs, self.src, ps.APP.C.paths)
        assert isinstance(docs, list), docs
        ps.APP.set_docs(docs)
        self.addCleanup(ps.APP.set_docs, None)
        age_tree(self.src)
        return docs

    def built(self, doc: Doc, *read: str) -> None:
        """Put a build of doc on screen whose recorder file lists its main file and `read`, baseline measured now."""
        pages = write_build(doc, BUILD1, None)
        (pages / (doc.main.stem + ".fls")).write_text(fls_reading(doc.main.name, *read), encoding="utf-8")
        source_mtime_store.expire_src_mtime(doc)
        source_mtime_store.write_built_src_mtime(doc, ps.APP.C.state)

    def stale(self) -> dict[str, bool]:
        """stale_build of each document as GET /api/docs answers it, with the 2 second memo expired."""
        for doc in ps.APP.docs:
            doc.mcache[2] = 0.0
        briefs = meta.docs_payload(ps.APP.docs, {}, 0, ps.APP.C.state, BUILDS)["docs"]
        return {b["key"]: b["stale_build"] for b in briefs}

    def pin_doc(self, rel: str) -> str:
        """The document POST /api/pin stores a pin on lines 1-1 of rel under, sent without `doc`."""
        code, body = self.call("POST", "/api/pin", {"file": rel, "lo": 1, "hi": 1, "page": 1, "note": "n"})
        self.assertEqual(code, 200, body)
        return self.pin(body["id"])["doc"]

    def test_latex_documents_on_roots_beside_each_other_keep_their_own_folders(self):
        """A paper and its supplement in sibling folders: nothing is set apart, a file goes to the document whose
        folder holds it, and an edit of one main file stales that document alone."""
        ms, si = self.serve(
            ["ms=본문:manuscript::paper.tex", "si=부록:supplement::si.tex"], "manuscript/paper.tex", "supplement/si.tex"
        )
        self.assertTrue(ms.apart.empty and si.apart.empty)
        self.built(ms)
        self.built(si)
        self.assertEqual((self.pin_doc("manuscript/paper.tex"), self.pin_doc("supplement/si.tex")), ("ms", "si"))
        rewrite_ahead(self.src / "supplement/si.tex")
        self.assertEqual(self.stale(), {"ms": False, "si": True})

    def test_a_latex_document_inside_anothers_folder_is_still_part_of_the_outer_one(self):
        """A chapter served on its own tab from a folder below the book's: nothing is set apart, the chapter's file
        goes to the chapter (the deeper folder) whatever the book's build read, and its edit stales both."""
        book, chapter = self.serve(
            ["book=책:manuscript::book.tex", "ch=장:manuscript/chapter::chapter.tex"],
            "manuscript/book.tex",
            "manuscript/chapter/chapter.tex",
        )
        self.assertTrue(book.apart.empty and chapter.apart.empty)
        self.built(book, "chapter/chapter.tex")
        self.built(chapter)
        self.assertEqual(self.pin_doc("manuscript/chapter/chapter.tex"), "ch")
        self.assertEqual(self.pin_doc("manuscript/book.tex"), "book")
        rewrite_ahead(self.src / "manuscript/chapter/chapter.tex")
        self.assertEqual(self.stale(), {"book": True, "ch": True})

    def test_a_figure_set_and_a_view_only_pdf_set_no_main_file_apart(self):
        """ms beside a figure document and a view-only PDF sets apart the figure folder and the PDF as before, and no
        main file."""
        write_figure_set_tree(self.src)
        ms, fig, rv = make_figure_set_docs(self.src, ps.APP.C.paths)
        self.assertEqual((ms.apart.folders, ms.apart.files, ms.apart.mains), ((("figs",),), (("reviewer.pdf",),), ()))
        self.assertTrue(fig.apart.empty and rv.apart.empty)

    def test_one_document_takes_every_file(self):
        """A single LaTeX document sets nothing apart and takes a file-only request for any file of its folder."""
        (only,) = self.serve(["ms=본문:manuscript::paper.tex"], "manuscript/paper.tex", "manuscript/intro.tex")
        self.assertTrue(only.apart.empty)
        self.assertEqual((self.pin_doc("manuscript/paper.tex"), self.pin_doc("manuscript/intro.tex")), ("ms", "ms"))
