"""Startup document selection (limn.administration.serve_documents) as it depends on document kinds.

Which kind a --doc path names, and the two startup decisions made on a parsed --doc before any Doc exists - whether
a document keyed main keeps the state-folder root, and which document's main file is the run's - follow
limn.runtime.documents.kind_builds_from_source, never a kind name. Every suffix other than .tex, .pdf, the figure map's and
.md is refused at this boundary (docs/handbook/code-style-roadmap.md §R10); src/limn/runtime/tests/test_startup.py DocArgs
pins the full refusal list and its messages.

Run: uv run pytest -q src/limn/administration/tests/test_serve_documents.py
"""

import shlex
import subprocess
import tempfile
import unicodedata
import unittest
from pathlib import Path

import pytest

from limn.administration import serve_documents
from limn.administration.serve_documents import (
    DocExtendedMalformed,
    DocExtendedWrongKind,
    DocFileMissing,
    DocKindUnknown,
    DocMainOutsideRoot,
    DocOutsideManuscript,
    RunDocuments,
)
from limn.builds.document_store import BuildConfig
from limn.builds.latex_build import compile_tex
from limn.builds.values import BuildOk
from limn.runtime.args import serve_parser
from limn.runtime.documents import MAP_SUFFIX, NO_APART, TEXT_SUFFIXES, Doc, PairDecl, RunPaths
from limn.runtime.startup import StartupRefused

from helpers import DEFAULT_ACCESS, needs_tex
from helpers_folder_names import two_spellings
from helpers_office import docx, hwp, hwpx

TEX = "\\documentclass{article}\n\\begin{document}\nx\n\\end{document}\n"
PDF = b"%PDF-1.4\n"
MAIN_TAKES = "--main takes the main file of a LaTeX (.tex) or Typst (.typ) manuscript"


class StartupTree(unittest.TestCase):
    """A manuscript with a LaTeX body, a lower-case .pdf, an upper-case .PDF and an SVG, and a state folder beside it."""

    def setUp(self):
        """Temporary manuscript and state folders; the manuscript path is resolved as pick_documents expects."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.ms = root / "repo"
        (self.ms / "sub").mkdir(parents=True)
        (self.ms / "main.tex").write_text(TEX, encoding="utf-8")
        (self.ms / "sub" / "review.pdf").write_bytes(PDF)
        (self.ms / "sub" / "SCAN.PDF").write_bytes(PDF)
        (self.ms / "sub" / "figure.svg").write_text("<svg/>", encoding="utf-8")
        (self.ms / "notes").mkdir()
        (self.ms / "notes" / "plan.md").write_text("# Plan\n", encoding="utf-8")
        (self.ms / "notes" / "README.MD").write_text("# Read me\n", encoding="utf-8")
        self.paths = RunPaths(self.ms, self.ms / "main.tex", root / "state")


class DocumentKindFromPath(StartupTree):
    """parse_doc_arg reads the kind from the path's suffix, case-insensitively, and refuses every other suffix."""

    def test_tex_and_pdf_suffixes_name_their_kinds_in_any_case(self):
        """main.tex is tex; review.pdf and SCAN.PDF are pdf - the suffix is compared lower-cased."""
        specs = ("ms=본문:main.tex", "rv=리뷰:sub/review.pdf", "sc=스캔:sub/SCAN.PDF")
        got = [serve_documents.parse_doc_arg(spec, self.ms) for spec in specs]
        self.assertEqual([d["kind"] for d in got], ["tex", "pdf", "pdf"])

    def test_a_md_suffix_in_any_case_names_a_markdown_document(self):
        """plan.md and README.MD are markdown documents (ADR-0025 D1): the file's folder is the document's folder, and
        its main is the .md itself."""
        got = [
            serve_documents.parse_doc_arg(spec, self.ms)
            for spec in ("nt=계획:notes/plan.md", "rd=안내:notes/README.MD")
        ]
        self.assertEqual([d["kind"] for d in got], ["markdown", "markdown"])
        self.assertEqual([d["main"] for d in got], [self.ms / "notes" / "plan.md", self.ms / "notes" / "README.MD"])
        self.assertEqual({d["src"] for d in got}, {self.ms / "notes"})

    def test_other_markdown_like_suffixes_are_still_refused(self):
        """Only .md opens a Markdown document: .markdown and .mdx are unknown kinds, named in the refusal with every
        accepted suffix (.txt is a text document, ADR-0029)."""
        for rel in ("notes/plan.markdown", "notes/plan.mdx"):
            with self.subTest(rel=rel):
                (self.ms / rel).write_text("# Plan\n", encoding="utf-8")
                got = serve_documents.parse_doc_arg("nt=계획:" + rel, self.ms)
                self.assertEqual(got, DocKindUnknown("nt", self.ms / rel))
                self.assertEqual(
                    serve_documents.doc_refusal_message(got),
                    "--doc nt: only .tex (LaTeX), .typ (Typst), .hwp or .hwpx (HWP), .docx (Word), .pdf (view-only), .limnmap.json (figure), .md (Markdown) or a text suffix (%s) are accepted: %s"
                    % (" ".join(sorted(TEXT_SUFFIXES)), self.ms / rel),
                )

    def test_the_root_form_refuses_a_markdown_document(self):
        """'::' gives a build root, and a Markdown document builds nothing: it is refused as a view-only PDF is."""
        got = serve_documents.parse_doc_arg("nt=계획:notes::plan.md", self.ms)
        self.assertEqual(got, DocExtendedWrongKind("nt", self.ms / "notes" / "plan.md"))

    def test_an_svg_is_not_a_document_kind(self):
        """A vector graphic file on its own is refused with its resolved path; the server never serves SVG."""
        self.assertEqual(
            serve_documents.parse_doc_arg("fg=그림:sub/figure.svg", self.ms),
            DocKindUnknown("fg", self.ms / "sub" / "figure.svg"),
        )


class BuildsFromSourceAtStartup(StartupTree):
    """The two startup decisions on parsed --doc values ask whether the kind builds from source."""

    def test_a_view_only_document_keyed_main_does_not_take_the_state_root(self):
        """Only a document built from source keyed main inherits the single-document layout at the state-folder root;
        a view-only PDF keyed main keeps its own docs/main folder."""
        docs = serve_documents.make_docs(["main=리뷰:sub/review.pdf", "ms=본문:main.tex"], self.ms, self.paths)
        self.assertIsInstance(docs, list)
        self.assertEqual([(d.key, d.kind, d.root) for d in docs], [("main", "pdf", False), ("ms", "tex", False)])
        self.assertEqual(docs[0].dir, self.paths.state / "docs" / "main")

    def test_the_run_main_skips_view_only_documents_listed_first(self):
        """The run's main file is the first document that builds from source, even behind two view-only PDFs."""
        got = serve_documents.pick_documents(
            self.ms, ["rv=리뷰:sub/review.pdf", "sc=스캔:sub/SCAN.PDF", "ms=본문:main.tex"], None
        )
        self.assertIsInstance(got, RunDocuments)
        self.assertEqual(got.main, self.ms / "main.tex")


class SingleMainAtStartup(StartupTree):
    """How a single-document run selects its main LaTeX file."""

    def test_nested_main_is_refused_even_with_a_root_namesake(self):
        """A nested --main is refused with a usable --doc argument whether or not its basename exists at the root."""
        for basename in ("main.tex", "other.tex"):
            nested = self.ms / "sub" / basename
            nested.write_text(TEX, encoding="utf-8")
            for main in (f"sub/{basename}", str(nested)):
                with self.subTest(main=main):
                    got = serve_documents.pick_documents(self.ms, [], main)
                    self.assertIsInstance(got, StartupRefused)
                    self.assertIn(f"--doc 'main=본문:.::sub/{basename}'", got.message)

    def test_nested_non_tex_main_keeps_single_document_build(self):
        """A nested LaTeX source with a .sty suffix keeps --main and names its folder as the new manuscript root."""
        folder = self.ms / "sub"
        main = folder / "paper.sty"
        main.write_text(TEX, encoding="utf-8")
        got = serve_documents.pick_documents(self.ms, [], "sub/paper.sty")
        self.assertIsInstance(got, StartupRefused)
        self.assertIn(f"--manuscript {shlex.quote(str(folder))} --main paper.sty", got.message)
        self.assertEqual(serve_documents.pick_documents(folder, [], "paper.sty"), RunDocuments(None, main))

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext")
    def test_nested_tex_symlink_to_style_builds_by_following_the_hint(self):
        """The printed hint keeps the .tex alias as --main when --doc would resolve it to a text document."""
        folder = self.ms / "sub"
        (folder / "draft.sty").write_text(TEX.replace("\nx\n", "\nWords from the linked draft.\n"), encoding="utf-8")
        (folder / "main.tex").symlink_to("draft.sty")
        refused = serve_documents.pick_documents(self.ms, [], "sub/main.tex")
        self.assertIsInstance(refused, StartupRefused)
        self.assertIn("--manuscript ", refused.message)
        hint = shlex.split(refused.message[refused.message.index("--manuscript ") :])[:4]
        self.assertEqual(hint, ["--manuscript", str(folder), "--main", "main.tex"])
        manuscript = Path(hint[1])
        picked = serve_documents.pick_documents(manuscript, [], hint[3])
        self.assertIsInstance(picked, RunDocuments)
        paths = RunPaths(manuscript, picked.main, self.paths.state)
        doc = Doc("main", "Body", legacy=True, paths=paths)
        result = compile_tex(doc, BuildConfig(paths.state, dpi=72, timeout=30), None)
        self.assertIsInstance(result, BuildOk, result)
        pdf = doc.dir / result.build / doc.pdf_name
        self.assertIn("Words from the linked draft.", subprocess.check_output(["pdftotext", str(pdf), "-"], text=True))

    @needs_tex("latexmk", "pdftoppm", "pdfinfo", "pdftotext")
    def test_nested_tex_hint_builds_with_an_input_above_the_main_folder(self):
        """Following the suggested --doc builds the nested main with its shared input from the manuscript root."""
        main = self.ms / "sub" / "main.tex"
        main.write_text(TEX.replace("\nx\n", "\n\\input{../shared.tex}\n"), encoding="utf-8")
        (self.ms / "shared.tex").write_text("Words from the shared input.\n", encoding="utf-8")
        refused = serve_documents.pick_documents(self.ms, [], "sub/main.tex")
        self.assertIsInstance(refused, StartupRefused)
        hint = shlex.split(refused.message.split("--doc ", 1)[1])[0]
        picked = serve_documents.pick_documents(self.ms, [hint], None)
        self.assertIsInstance(picked, RunDocuments)
        doc = serve_documents.docs_of(picked.docs, self.paths)[0]
        result = compile_tex(doc, BuildConfig(self.paths.state, dpi=72, timeout=30), None)
        self.assertIsInstance(result, BuildOk, result)
        pdf = doc.dir / result.build / doc.pdf_name
        rendered = subprocess.check_output(["pdftotext", str(pdf), "-"], text=True)
        self.assertIn("Words from the shared input.", rendered)

    def test_auto_detection_ignores_documentclass_in_comments(self):
        """Full-line and trailing comments are ignored, but an escaped percent does not hide a real command."""
        main = self.ms / "main.tex"
        main.write_text(r"\newcommand{\pct}{\%} " + TEX, encoding="utf-8")
        (self.ms / "chapter.tex").write_text(
            "% " + TEX + r"\newcommand{\pct}{\%} % \documentclass{report}" + "\n" + r"\\% \documentclass{book}" + "\n",
            encoding="utf-8",
        )
        self.assertEqual(serve_documents.pick_documents(self.ms, [], None), RunDocuments(None, main))


class MarkdownAtStartup(StartupTree):
    """A Markdown document builds nothing, so the two startup decisions treat it as they treat a view-only PDF, and
    --main never makes one."""

    def test_a_markdown_document_keyed_main_does_not_take_the_state_root(self):
        """main=계획:notes/plan.md keeps its own docs/main folder: the state-folder root is a built document's."""
        docs = serve_documents.make_docs(["main=계획:notes/plan.md", "ms=본문:main.tex"], self.ms, self.paths)
        self.assertIsInstance(docs, list)
        self.assertEqual([(d.key, d.kind, d.root) for d in docs], [("main", "markdown", False), ("ms", "tex", False)])
        self.assertTrue(docs[0].renders_in_browser)
        self.assertEqual(docs[0].apart, NO_APART)

    def test_the_run_main_skips_a_markdown_document_listed_first(self):
        """The run's main file is the LaTeX one behind the Markdown document; with Markdown alone it is the .md."""
        got = serve_documents.pick_documents(self.ms, ["nt=계획:notes/plan.md", "ms=본문:main.tex"], None)
        self.assertIsInstance(got, RunDocuments)
        self.assertEqual(got.main, self.ms / "main.tex")
        alone = serve_documents.pick_documents(self.ms, ["nt=계획:notes/plan.md"], None)
        self.assertIsInstance(alone, RunDocuments)
        self.assertEqual(alone.main, self.ms / "notes" / "plan.md")

    def test_main_never_names_a_markdown_document(self):
        """--main is the LaTeX main of a single-document run: a .md there, in any case and even when it exists, is
        refused with the --doc form, not built as LaTeX; a .tex --main is served as before."""
        for main in ("notes/plan.md", "notes/README.MD", "missing.md"):
            with self.subTest(main=main):
                self.assertEqual(
                    serve_documents.pick_documents(self.ms, [], main),
                    StartupRefused(
                        "--main takes the main file of a LaTeX (.tex) or Typst (.typ) manuscript - a Markdown document is served with --doc <key>=<name>:%s"
                        % main
                    ),
                )
        self.assertEqual(
            serve_documents.pick_documents(self.ms, [], "main.tex"), RunDocuments(None, self.ms / "main.tex")
        )

    def test_main_never_names_a_text_document(self):
        """A text suffix (ADR-0029) as --main, in any case and whether or not the file exists, is refused with the --doc
        form that registers a text document, not built as LaTeX; a .tex --main is still served, and so is LaTeX's own
        source suffix (.bib .sty .cls .bst), which can hold a LaTeX main."""
        for main in ("figs/plot.py", "notes/todo.TXT", "missing.yaml"):
            with self.subTest(main=main):
                self.assertEqual(
                    serve_documents.pick_documents(self.ms, [], main),
                    StartupRefused(
                        "--main takes the main file of a LaTeX (.tex) or Typst (.typ) manuscript - a text document is served with --doc <key>=<name>:%s"
                        % main
                    ),
                )
        self.assertEqual(
            serve_documents.pick_documents(self.ms, [], "main.tex"), RunDocuments(None, self.ms / "main.tex")
        )
        for main in ("figs/out/figures.limnmap.json", "Figures.LIMNMAP.JSON"):
            with self.subTest(figure_map=main):
                self.assertEqual(
                    serve_documents.pick_documents(self.ms, [], main),
                    StartupRefused(
                        "--main takes the main file of a LaTeX (.tex) or Typst (.typ) manuscript - a figure document is served with --doc <key>=<name>:%s"
                        % main
                    ),
                )
        for name in ("paper.sty", "paper.CLS", "refs.bib", "style.bst"):
            with self.subTest(latex_own=name):
                (self.ms / name).write_text("\\documentclass{article}\\begin{document}x\\end{document}\n")
                self.assertEqual(serve_documents.pick_documents(self.ms, [], name), RunDocuments(None, self.ms / name))

    def test_main_never_names_a_document_that_no_compiler_builds(self):
        """A HWP, Word or PDF document given as --main is refused with the --doc form that opens it. A PDF used to go to
        latexmk, and an old Word file was looked for as a .tex. Whether the file exists makes no difference."""
        (self.ms / "printed.pdf").write_bytes(PDF)
        opens = "a %s document is served with --doc <key>=<name>:%s"
        for main, how in (
            ("report.hwp", opens % ("HWP or Word", "report.hwp")),
            ("form.HWPX", opens % ("HWP or Word", "form.HWPX")),
            ("paper.docx", opens % ("HWP or Word", "paper.docx")),
            ("printed.pdf", opens % ("PDF", "printed.pdf")),
            (
                "old.doc",
                "save the old Word format (.doc) as .docx in Word, and serve that with --doc <key>=<name>:<path>",
            ),
        ):
            with self.subTest(main=main):
                self.assertEqual(
                    serve_documents.pick_documents(self.ms, [], main), StartupRefused("%s - %s" % (MAIN_TAKES, how))
                )

    def test_main_never_names_a_dot_named_file(self):
        """A --main that is a dotfile (.py, a dotfile with no suffix; .draft.tex), sits in a dot-named folder or is a
        link into one is refused with the dot-named part, as a --doc path is (DocDotNamed); detection never lists a
        dotfile, so a manuscript whose only other top-level LaTeX main is .draft.tex detects main.tex."""
        (self.ms / ".Private").mkdir()
        for rel in (".py", ".draft.tex", ".Private/main.tex"):
            (self.ms / rel).write_text(TEX, encoding="utf-8")
        (self.ms / "alias.tex").symlink_to(".Private/main.tex")
        for main, dot, real in (
            (".py", ".py", ".py"),
            (".draft.tex", ".draft.tex", ".draft.tex"),
            (".Private/main.tex", ".Private", ".Private/main.tex"),
            ("alias.tex", ".Private", ".Private/main.tex"),
        ):
            with self.subTest(main=main):
                self.assertEqual(
                    serve_documents.pick_documents(self.ms, [], main),
                    StartupRefused(
                        "The main .tex has a dot-named part (%s) - Limn never reads a file under a dot-named part of "
                        "the manuscript (.git, .env, ...), so it cannot serve it: %s" % (dot, self.ms / real)
                    ),
                )
        (self.ms / "alias.tex").unlink()  # a link is listed by its own name, as the shell's glob lists it
        self.assertEqual(serve_documents.pick_documents(self.ms, [], None), RunDocuments(None, self.ms / "main.tex"))


class SetApartAtStartup(StartupTree):
    """docs_of gives a LaTeX document what other documents inside its build root own (limn.runtime.documents.apart_paths),
    and no other kind anything (docs/handbook/build-sync.md §원고 변화 감지)."""

    def setUp(self):
        """Add a figure folder figs/ with its map, and reviewer.pdf in the manuscript root."""
        super().setUp()
        (self.ms / "figs").mkdir()
        (self.ms / "figs" / "figures.limnmap.json").write_text("{}", encoding="utf-8")
        (self.ms / "reviewer.pdf").write_bytes(PDF)
        self.specs = ["ms=본문:main.tex", "fig=그림:figs/figures.limnmap.json", "rv=리뷰:reviewer.pdf"]

    def test_the_latex_document_sets_the_figure_folder_and_the_reviewer_pdf_apart(self):
        """ms gets the folder figs and the file reviewer.pdf; the figure and the view-only document get nothing."""
        docs = serve_documents.make_docs(self.specs, self.ms, self.paths)
        self.assertIsInstance(docs, list)
        ms, fig, rv = docs
        self.assertEqual((ms.apart.folders, ms.apart.files), ((("figs",),), (("reviewer.pdf",),)))
        self.assertEqual((fig.apart, rv.apart), (NO_APART, NO_APART))

    def test_a_single_latex_document_sets_nothing_apart(self):
        """Without any other document the list is whole."""
        docs = serve_documents.make_docs(["ms=본문:main.tex"], self.ms, self.paths)
        self.assertEqual(docs[0].apart, NO_APART)

    def test_a_second_latex_document_is_not_set_apart_and_owns_only_what_is_inside_its_root(self):
        """ms sets the figure folder apart but not the LaTeX document rr/ beside it; rr's build root rr/ holds no other
        document, so it sets nothing apart."""
        (self.ms / "rr").mkdir()
        (self.ms / "rr" / "reply.tex").write_text(TEX, encoding="utf-8")
        docs = serve_documents.make_docs(
            ["ms=본문:main.tex", "rr=답변:rr/reply.tex", "fig=그림:figs/figures.limnmap.json"], self.ms, self.paths
        )
        self.assertIsInstance(docs, list)
        ms, rr, fig = docs
        self.assertEqual((ms.apart.folders, rr.apart, fig.apart), ((("figs",),), NO_APART, NO_APART))


class DocStartLine(unittest.TestCase):
    """doc_start_line is the stdout line server.prepare prints per --doc document, byte for byte as operators see it."""

    def test_a_latex_document_with_a_started_build_reads_latex(self):
        """tex prints 'LaTeX' and three spaces after the key padded to ten, then the path and the build note."""
        self.assertEqual(
            serve_documents.doc_start_line("ms", "tex", "main.tex", True),
            "doc    ms         LaTeX    main.tex  (build started)",
        )

    def test_a_view_only_document_without_a_build_reads_view_only(self):
        """pdf prints 'view-only'; a document whose startup build was skipped carries no note."""
        self.assertEqual(
            serve_documents.doc_start_line("rv", "pdf", "sub/review.pdf", False),
            "doc    rv         view-only sub/review.pdf",
        )

    def test_a_markdown_document_reads_markdown_aligned_with_view_only(self):
        """markdown prints 'Markdown' and one space, as wide as 'view-only' (a .md --doc path, never built)."""
        self.assertEqual(
            serve_documents.doc_start_line("nt", "markdown", "notes/plan.md", False),
            "doc    nt         Markdown  notes/plan.md",
        )


class FigureRegistration(unittest.TestCase):
    """A --doc path ending in documents.MAP_SUFFIX registers a figure document (docs/handbook/domain.md §여러 문서): its
    folder is the root before '::' or the map's folder, and every other suffix stays refused."""

    def setUp(self):
        """A manuscript with a body, a view-only PDF, a figure map under figs/out, a plain .json beside it, an
        upper-case map name in another folder, and a map outside the manuscript."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.ms = root / "repo"
        (self.ms / "figs" / "out").mkdir(parents=True)
        (self.ms / "figs" / "upper").mkdir()
        (self.ms / "main.tex").write_text("\\documentclass{article}\n", encoding="utf-8")
        (self.ms / "review.pdf").write_bytes(b"%PDF-1.4\n")
        self.map = self.ms / "figs" / "out" / "figures.limnmap.json"
        self.map.write_text("{}", encoding="utf-8")
        (self.ms / "figs" / "out" / "figures.json").write_text("{}", encoding="utf-8")
        (self.ms / "figs" / "upper" / "Figures.LIMNMAP.JSON").write_text("{}", encoding="utf-8")
        (root / "outside.limnmap.json").write_text("{}", encoding="utf-8")
        self.paths = RunPaths(self.ms, self.ms / "main.tex", root / "state")

    def test_a_map_path_is_a_figure_document_rooted_at_the_maps_folder(self):
        """Without '::' the document's folder - the base of the map's source paths - is the folder holding the map."""
        d = serve_documents.parse_doc_arg("fig=그림:figs/out/figures.limnmap.json", self.ms)
        self.assertEqual((d["kind"], d["src"], d["main"]), ("figure", self.ms / "figs" / "out", self.map))

    def test_the_root_form_roots_a_figure_document_at_the_folder_before_the_separator(self):
        """ROOT::REL/x.limnmap.json keeps the map as main and makes ROOT the document's folder."""
        d = serve_documents.parse_doc_arg("fig=그림:figs::out/figures.limnmap.json", self.ms)
        self.assertEqual((d["kind"], d["src"], d["main"]), ("figure", self.ms / "figs", self.map))

    def test_a_document_opens_by_either_spelling_of_its_name(self):
        """--doc typed composed finds the file and folder the disk holds taken apart, in every form of the option, and
        the document has the disk's names; --main does as well."""
        typed, listed = (unicodedata.normalize(form, "그림") for form in ("NFC", "NFD"))
        folder = self.ms / listed
        folder.mkdir()
        for name in (listed + ".pdf", listed + ".tex", listed + ".limnmap.json"):
            (folder / name).write_text("\\documentclass{article}", encoding="utf-8")
        for path, file, root in (
            ("%s/%s.pdf" % (typed, typed), listed + ".pdf", folder),
            ("%s::%s.tex" % (typed, typed), listed + ".tex", folder),
            (".::%s/%s.limnmap.json" % (typed, typed), listed + ".limnmap.json", self.ms),
        ):
            d = serve_documents.parse_doc_arg("k=그림:" + path, self.ms)
            self.assertEqual((d["main"], d["src"]), (folder / file, root))
        picked = serve_documents.pick_documents(folder, [], typed + ".tex")
        self.assertEqual(picked.main, folder / (listed + ".tex"))

    def test_the_document_of_two_spellings_is_the_one_that_was_typed(self):
        """With a file of each spelling in the folder each --doc has its own."""
        two_spellings(self.ms)
        for form in ("NFC", "NFD"):
            (self.ms / (unicodedata.normalize(form, "그림") + ".pdf")).write_bytes(b"%PDF-1.4\n")
        for form in ("NFC", "NFD"):
            name = unicodedata.normalize(form, "그림") + ".pdf"
            self.assertEqual(serve_documents.parse_doc_arg("k=그림:" + name, self.ms)["main"], self.ms / name)

    def test_a_missing_map_refuses_startup_like_a_missing_file(self):
        """A map that does not exist is DocFileMissing, and the server refuses to start with the same words a missing
        view-only PDF gets."""
        missing = self.ms / "figs" / "out" / "none.limnmap.json"
        self.assertEqual(
            serve_documents.parse_doc_arg("fig=그림:figs/out/none.limnmap.json", self.ms),
            DocFileMissing("fig", missing),
        )
        self.assertEqual(
            serve_documents.pick_documents(self.ms, ["ms=본문:main.tex", "fig=그림:figs/out/none.limnmap.json"], None),
            StartupRefused("--doc fig: the file does not exist: %s" % missing),
        )

    def test_only_the_exact_map_suffix_names_a_figure(self):
        """An upper-case map suffix is an unknown kind - neither a figure nor a text document, though it ends in .json
        - and the refusal lists every accepted suffix (docs/handbook/code-style-roadmap.md §R10). A plain .json is a
        text document (ADR-0029), never a figure."""
        rel = "figs/upper/Figures.LIMNMAP.JSON"
        got = serve_documents.parse_doc_arg("fig=그림:" + rel, self.ms)
        self.assertEqual(got, DocKindUnknown("fig", self.ms / rel))
        self.assertEqual(
            serve_documents.doc_refusal_message(got),
            "--doc fig: only .tex (LaTeX), .typ (Typst), .hwp or .hwpx (HWP), .docx (Word), .pdf (view-only), .limnmap.json (figure), .md (Markdown) or a text suffix (%s) are accepted: %s"
            % (" ".join(sorted(TEXT_SUFFIXES)), self.ms / rel),
        )
        got = serve_documents.parse_doc_arg("fig=그림:figs/out/figures.json", self.ms)
        self.assertIsInstance(got, dict)
        self.assertEqual(got["kind"], "text")  # type: ignore[index]

    def test_the_root_form_has_one_root_and_one_main_file(self):
        """A second '::' and a side left empty are refused with the path as it was written."""
        for path in (".::sub::main.tex", "::main.tex", ".::", " :: "):
            with self.subTest(path):
                got = serve_documents.parse_doc_arg("a=본문:" + path, self.ms)
                self.assertIsInstance(got, DocExtendedMalformed)
                self.assertEqual(got.path.strip(), path.strip())

    def test_the_root_form_takes_latex_or_a_map_and_refuses_a_pdf(self):
        """'::' is for a document with a folder of its own: a LaTeX main or a figure map, never a view-only PDF."""
        got = serve_documents.parse_doc_arg("rv=코멘트:.::review.pdf", self.ms)
        self.assertEqual(got, DocExtendedWrongKind("rv", self.ms / "review.pdf"))
        self.assertEqual(
            serve_documents.doc_refusal_message(got),
            "--doc rv: the '::' form is only for LaTeX (.tex) and Typst (.typ) documents and figure maps (.limnmap.json): %s"
            % (self.ms / "review.pdf"),
        )

    def test_a_map_outside_the_manuscript_or_its_root_is_refused(self):
        """A map reached through ../ from the manuscript, or from the root of the '::' form, is refused before its
        existence is checked."""
        self.assertEqual(
            serve_documents.parse_doc_arg("fig=그림:../outside.limnmap.json", self.ms),
            DocOutsideManuscript("fig", "path", self.ms, self.ms.parent / "outside.limnmap.json"),
        )
        self.assertEqual(
            serve_documents.parse_doc_arg("fig=그림:figs::../main.limnmap.json", self.ms),
            DocMainOutsideRoot("fig", self.ms / "main.limnmap.json"),
        )

    def test_a_figure_document_is_watched_takes_line_pins_and_keeps_its_own_folder(self):
        """Keyed main, a figure document still gets docs/main (only a document built from source takes the state
        root); it is watched, takes line pins (so is not view-only), shows revisions (its drawing files' history and
        the overlay of two builds), has an element map, and its PDF copy is named after the map."""
        docs = serve_documents.make_docs(
            ["main=그림:figs::out/figures.limnmap.json", "ms=본문:main.tex"], self.ms, self.paths
        )
        fig = docs[0]
        self.assertEqual(
            (fig.kind, fig.root, fig.dir, fig.pdf_name),
            ("figure", False, self.paths.state / "docs" / "main", "figures.pdf"),
        )
        self.assertEqual(
            (
                fig.builds_from_source,
                fig.watches_files,
                fig.takes_line_pins,
                fig.shows_revisions,
                fig.view_only,
                fig.has_element_map,
            ),
            (False, True, True, True, False, True),
        )

    def test_the_run_main_is_never_a_figure_map(self):
        """The run's main file is the first document built from source, even behind a figure document."""
        got = serve_documents.pick_documents(
            self.ms, ["fig=그림:figs/out/figures.limnmap.json", "ms=본문:main.tex"], None
        )
        self.assertIsInstance(got, RunDocuments)
        self.assertEqual(got.main, self.ms / "main.tex")

    def test_the_startup_line_names_a_figure(self):
        """A figure document's startup line reads 'figure' in the label column, aligned with 'view-only'."""
        self.assertEqual(
            serve_documents.doc_start_line("fig", "figure", "figs/out/figures.limnmap.json", False),
            "doc    fig        figure    figs/out/figures.limnmap.json",
        )

    def test_the_shell_mirror_accepts_the_same_suffix(self):
        """instance_documents.sh names the Python suffix in each of its exact-case patterns - the two of --doc
        registration, the missing map a build command excuses (map_awaits_build's mirror) and doc_kind_of's for
        DOC_BUILDS - so limn add, limn doc add --build, limn doc build and the server agree."""
        sh = (Path(serve_documents.__file__).parent / "instance_documents.sh").read_text(encoding="utf-8")
        self.assertEqual(sh.count("*" + MAP_SUFFIX), 4)


MAP_FILE = "figs/out/figures.limnmap.json"  # the figure map of DocBuildsAtStartup's manuscript


class DocBuildsAtStartup(unittest.TestCase):
    """--doc-build KEY=PATH (docs/adr/0059-figure-document-builds.md D1-D2): only a figure document of the run takes a
    build command, once, named relative to --manuscript, and its file - links resolved - must be an executable regular
    file of the manuscript tree (not under a dot-named part, not in the state folder). parse_doc_builds is the pure
    rule; pick_doc_builds adds the file check; run_doc_builds turns a refusal into the server's refusal to start."""

    def setUp(self):
        """A manuscript with a body, a figure map under figs/out, the command figs/build.sh (executable), a script
        without the execute bit, an executable under .tools/, one in a state folder inside the manuscript and one
        outside it, and links into and out of the tree."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.ms = root / "repo"
        self.state = self.ms / "limn-state"
        for folder in ("figs/out", ".tools", "limn-state", "figs/bin"):
            (self.ms / folder).mkdir(parents=True)
        (self.ms / "main.tex").write_text(TEX, encoding="utf-8")
        (self.ms / "figs" / "out" / "figures.limnmap.json").write_text("{}", encoding="utf-8")
        for path, mode in (
            (self.ms / "figs" / "build.sh", 0o755),
            (self.ms / "figs" / "plain.sh", 0o644),
            (self.ms / ".tools" / "build.sh", 0o755),
            (self.ms / "limn-state" / "build.sh", 0o755),
            (root / "outside.sh", 0o755),
        ):
            path.write_text("#!/bin/sh\n", encoding="utf-8")
            path.chmod(mode)
        (self.ms / "figs" / "bin" / "inside").symlink_to(self.ms / "figs" / "build.sh")
        (self.ms / "figs" / "bin" / "outside").symlink_to(root / "outside.sh")
        (self.ms / "figs" / "bin" / "hidden").symlink_to(self.ms / ".tools" / "build.sh")
        self.docs = serve_documents.parse_docs(["ms=본문:main.tex", "fig=그림:figs::out/figures.limnmap.json"], self.ms)
        self.kinds = {"ms": "tex", "fig": "figure"}

    def pick(self, *specs):
        """pick_doc_builds over this run's documents."""
        return serve_documents.pick_doc_builds(list(specs), self.docs, self.ms, self.state)

    def test_the_pure_rule_checks_form_key_kind_repetition_and_path_in_order(self):
        """Each refusal of parse_doc_builds, reading no file; an accepted value is the path as given, stripped."""
        parse = serve_documents.parse_doc_builds
        self.assertEqual(parse([" fig = figs/build.sh "], self.kinds), {"fig": Path("figs/build.sh")})
        self.assertEqual(parse([], self.kinds), {})
        for specs, refusal in (
            (["figs/build.sh"], serve_documents.DocBuildNotKeyed("figs/build.sh")),
            (["gone=figs/build.sh"], serve_documents.DocBuildUnknownKey("gone", ("ms", "fig"))),
            (["ms=figs/build.sh"], serve_documents.DocBuildNotFigure("ms")),
            (["fig=a.sh", "fig=b.sh"], serve_documents.DocBuildRepeated("fig")),
            (["fig= "], serve_documents.DocBuildPathEmpty("fig")),
            (["fig=/srv/build.sh"], serve_documents.DocBuildAbsolute("fig", "/srv/build.sh")),
        ):
            with self.subTest(specs=specs):
                self.assertEqual(parse(specs, self.kinds), refusal)

    def test_an_executable_of_the_tree_is_accepted_directly_or_through_a_link_inside_it(self):
        """figs/build.sh, and a link inside the tree to it, are accepted as the paths given (resolved only when run)."""
        self.assertEqual(self.pick("fig=figs/build.sh"), {"fig": Path("figs/build.sh")})
        self.assertEqual(self.pick("fig=figs/bin/inside"), {"fig": Path("figs/bin/inside")})

    def test_a_file_outside_the_tree_or_not_executable_is_refused(self):
        """Outside the manuscript (by .. or a link), under a dot-named part (directly or by a link), in the state
        folder: DocBuildOutsideTree. Missing, a folder, or without the execute bit: DocBuildNotExecutable."""
        for rel in ("../outside.sh", "figs/bin/outside", ".tools/build.sh", "figs/bin/hidden", "limn-state/build.sh"):
            with self.subTest(rel=rel):
                self.assertEqual(self.pick("fig=" + rel), serve_documents.DocBuildOutsideTree("fig", Path(rel)))
        for rel in ("figs/missing.sh", "figs/out", "figs/plain.sh"):
            with self.subTest(rel=rel):
                self.assertEqual(self.pick("fig=" + rel), serve_documents.DocBuildNotExecutable("fig", Path(rel)))

    def test_a_run_without_doc_has_no_figure_document_to_give_a_command(self):
        """Without --doc the run serves main alone, a LaTeX document: any --doc-build is refused as not a figure."""
        self.assertEqual(
            serve_documents.pick_doc_builds(["main=figs/build.sh"], None, self.ms, self.state),
            serve_documents.DocBuildNotFigure("main"),
        )

    def test_a_refusal_stops_startup_with_its_text_and_the_documents_carry_their_commands(self):
        """run_doc_builds answers StartupRefused naming --doc-build and the key; accepted commands reach the figure
        document (runs_build_command, rebuildable) and no other."""
        refused = serve_documents.run_doc_builds(["fig=figs/plain.sh"], self.docs, self.ms, self.state)
        self.assertIsInstance(refused, StartupRefused)
        self.assertIn("--doc-build fig", refused.message)
        builds = serve_documents.run_doc_builds(["fig=figs/build.sh"], self.docs, self.ms, self.state)
        paths = RunPaths(self.ms, self.ms / "main.tex", self.state)
        ms, fig = serve_documents.docs_of(self.docs, paths, builds)
        self.assertEqual(
            (fig.build_command, fig.runs_build_command, fig.rebuildable), (Path("figs/build.sh"), True, True)
        )
        self.assertEqual((ms.build_command, ms.runs_build_command, ms.rebuildable), (None, False, True))
        _, plain = serve_documents.docs_of(self.docs, paths)
        self.assertEqual((plain.runs_build_command, plain.rebuildable), (False, False))

    def test_a_figure_map_with_a_build_command_may_be_missing_when_its_folder_exists(self):
        """A fresh clone (ADR-0059 D8): fig's map is not there yet. Given a build command (built), the '::' form whose
        document folder exists is accepted as a figure document; without one, or when the plain form's map folder is
        missing too, or for a file that is no figure map, the refusal is DocFileMissing as before."""
        (self.ms / "figs" / "out" / "figures.limnmap.json").unlink()
        (self.ms / "figs" / "out").rmdir()
        spec = "fig=그림:figs::out/figures.limnmap.json"
        got = serve_documents.parse_doc_arg(spec, self.ms, {"fig"})
        assert isinstance(got, dict), got
        self.assertEqual((got["kind"], got["src"], got["main"]), ("figure", self.ms / "figs", self.ms / MAP_FILE))
        missing = serve_documents.DocFileMissing("fig", self.ms / MAP_FILE)
        self.assertEqual(serve_documents.parse_doc_arg(spec, self.ms), missing)
        self.assertEqual(serve_documents.parse_doc_arg("fig=그림:" + MAP_FILE, self.ms, {"fig"}), missing)
        self.assertEqual(
            serve_documents.parse_doc_arg("ms=본문:gone.tex", self.ms, {"ms"}),
            serve_documents.DocFileMissing("ms", self.ms / "gone.tex"),
        )
        (self.ms / "figs" / "out").mkdir()
        got = serve_documents.parse_doc_arg("fig=그림:" + MAP_FILE, self.ms, {"fig"})
        assert isinstance(got, dict), got
        self.assertEqual(got["src"], self.ms / "figs" / "out")

    def test_pick_documents_lets_the_keys_of_doc_build_start_without_their_map(self):
        """pick_documents reads the keys of the --doc-build values: with fig's entry the run's documents are picked
        although the map is missing; without it the run is refused with the missing file."""
        (self.ms / "figs" / "out" / "figures.limnmap.json").unlink()
        specs = ["ms=본문:main.tex", "fig=그림:figs::out/figures.limnmap.json"]
        got = serve_documents.pick_documents(self.ms, specs, None, ["fig=figs/build.sh"])
        self.assertIsInstance(got, RunDocuments)
        refused = serve_documents.pick_documents(self.ms, specs, None)
        self.assertIsInstance(refused, StartupRefused)
        self.assertIn("figures.limnmap.json", refused.message)

    def test_the_startup_note_of_a_map_awaiting_its_build(self):
        """doc_awaiting_map_line: the startup build runs the command first (with --no-build too: nothing is imported)."""
        self.assertEqual(
            serve_documents.doc_awaiting_map_line("fig", MAP_FILE),
            "note   fig        no figure map yet (figs/out/figures.limnmap.json) - the startup build runs its build "
            "command first",
        )

    def test_every_refusal_has_a_message(self):
        """doc_build_refusal_message answers an English sentence naming --doc-build for every refusal: the command line speaks English."""
        for refusal in (
            serve_documents.DocBuildNotKeyed("x"),
            serve_documents.DocBuildUnknownKey("x", ("ms",)),
            serve_documents.DocBuildNotFigure("x"),
            serve_documents.DocBuildRepeated("x"),
            serve_documents.DocBuildPathEmpty("x"),
            serve_documents.DocBuildAbsolute("x", "/x"),
            serve_documents.DocBuildOutsideTree("x", Path("x")),
            serve_documents.DocBuildNotExecutable("x", Path("x")),
        ):
            with self.subTest(refusal=type(refusal).__name__):
                said = serve_documents.doc_build_refusal_message(refusal)
                self.assertIn("--doc-build", said)
                self.assertTrue(said.isascii(), said)


class PairsAtStartup(unittest.TestCase):
    """--pair SOURCE=TRANSLATION (docs/superpowers/specs/2026-12-18-translation-pair-documents-design.md §1): both keys
    name documents of the run, differ, and both are LaTeX documents built from source; a document belongs to one pair.
    parse_pairs is the pure rule; run_pairs turns a refusal into the server's refusal to start."""

    def setUp(self):
        """A manuscript with four LaTeX bodies, a Markdown note, a view-only PDF and a figure map."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ms = Path(tmp.name).resolve() / "repo"
        (self.ms / "figs").mkdir(parents=True)
        for name in ("main.tex", "en.tex", "ja.tex", "fr.tex"):
            (self.ms / name).write_text(TEX, encoding="utf-8")
        (self.ms / "notes.md").write_text("# notes\n", encoding="utf-8")
        (self.ms / "view.pdf").write_bytes(PDF)
        (self.ms / "figs" / "figures.limnmap.json").write_text("{}", encoding="utf-8")
        docs = serve_documents.parse_docs(
            [
                "ms=본문:main.tex",
                "en=영문:en.tex",
                "ja=일문:ja.tex",
                "fr=불문:fr.tex",
                "notes=메모:notes.md",
                "pdf=PDF:view.pdf",
                "fig=그림:figs/figures.limnmap.json",
            ],
            self.ms,
        )
        assert isinstance(docs, list), docs
        self.docs = docs

    def test_pair_names_two_declared_latex_documents(self):
        """A value names the source, then the translation; the key of the pair is the value."""
        got = serve_documents.parse_pairs(["ms=en"], self.docs)
        self.assertEqual(got, (PairDecl("ms", "en"),))
        self.assertEqual((got[0].source, got[0].translation, got[0].key), ("ms", "en", "ms=en"))

    def test_pairs_keep_the_order_given(self):
        """Several values give several pairs, in the order of the command line."""
        self.assertEqual(
            serve_documents.parse_pairs(["ja=fr", "ms=en"], self.docs), (PairDecl("ja", "fr"), PairDecl("ms", "en"))
        )
        self.assertEqual(serve_documents.parse_pairs([], self.docs), ())

    def test_a_value_without_one_equals_sign_is_refused(self):
        """No '=' or more than one, or an empty side, is PairBadShape."""
        for raw in ("ms", "ms=en=ja", "=en", "ms=", " = ", ""):
            with self.subTest(raw=raw):
                self.assertEqual(serve_documents.parse_pairs([raw], self.docs), serve_documents.PairBadShape(raw))

    def test_an_unknown_key_is_refused(self):
        """A key no document of the run has - either side - is PairUnknownKey."""
        self.assertEqual(
            serve_documents.parse_pairs(["gone=en"], self.docs), serve_documents.PairUnknownKey("gone=en", "gone")
        )
        self.assertEqual(
            serve_documents.parse_pairs(["ms=gone"], self.docs), serve_documents.PairUnknownKey("ms=gone", "gone")
        )
        self.assertEqual(serve_documents.parse_pairs(["ms=en"], None), serve_documents.PairUnknownKey("ms=en", "ms"))

    def test_a_document_paired_with_itself_is_refused(self):
        """Both sides the same key is PairSameDocument."""
        self.assertEqual(serve_documents.parse_pairs(["ms=ms"], self.docs), serve_documents.PairSameDocument("ms=ms"))
        self.assertEqual(
            serve_documents.parse_pairs(["main=main"], None), serve_documents.PairSameDocument("main=main")
        )

    def test_a_markdown_text_figure_or_view_only_document_is_refused(self):
        """Only a document built from source (a LaTeX document) is a side of a pair; the value names the key."""
        for raw, key in (("ms=notes", "notes"), ("pdf=ms", "pdf"), ("ms=fig", "fig"), ("notes=pdf", "notes")):
            with self.subTest(raw=raw):
                self.assertEqual(serve_documents.parse_pairs([raw], self.docs), serve_documents.PairNotLatex(raw, key))

    def test_a_document_in_two_pairs_is_refused(self):
        """A document is in one pair only: as source and translation of two pairs, twice as source, twice as translation."""
        for values, raw, key in (
            (["ms=en", "ja=ms"], "ja=ms", "ms"),
            (["ms=en", "en=ja"], "en=ja", "en"),
            (["ms=en", "ms=ja"], "ms=ja", "ms"),
            (["ms=en", "ja=en"], "ja=en", "en"),
            (["ms=en", "ms=en"], "ms=en", "ms"),
        ):
            with self.subTest(values=values):
                self.assertEqual(
                    serve_documents.parse_pairs(values, self.docs), serve_documents.PairDocumentTwice(raw, key)
                )

    def test_a_refused_pair_stops_the_start(self):
        """run_pairs answers StartupRefused whose text names --pair, the value and the rule; an accepted list passes."""
        refused = serve_documents.run_pairs(["ms=notes"], self.docs)
        self.assertIsInstance(refused, StartupRefused)
        self.assertIn("--pair ms=notes", refused.message)
        self.assertIn("notes", refused.message)
        self.assertEqual(serve_documents.run_pairs(["ms=en"], self.docs), (PairDecl("ms", "en"),))

    def test_every_refusal_has_a_message(self):
        """pair_refusal_message answers an English sentence naming --pair for every refusal: the command line speaks English."""
        for refusal in (
            serve_documents.PairBadShape("x"),
            serve_documents.PairUnknownKey("x=y", "x"),
            serve_documents.PairSameDocument("x=x"),
            serve_documents.PairNotLatex("x=y", "y"),
            serve_documents.PairDocumentTwice("x=y", "y"),
        ):
            with self.subTest(refusal=type(refusal).__name__):
                said = serve_documents.pair_refusal_message(refusal)
                self.assertIn("--pair", said)
                self.assertTrue(said.isascii(), said)

    def test_no_pair_argument_gives_no_pairs(self):
        """A command line without --pair gives no pairs (RunConfig.pairs)."""
        parsed = serve_parser("d", "v", "figure").parse_args(["--manuscript", str(self.ms)])
        self.assertEqual(parsed.pair, [])

    def test_configure_run_carries_the_pairs_and_stops_on_a_refused_one(self):
        """configure_run puts the declared pairs into the run settings; a refused value is a StartupRefused."""
        from limn import server

        state = self.ms.parent / "state"

        def configure(*extra):
            """configure_run for two documents and the given extra arguments."""
            argv = ["--manuscript", str(self.ms), "--state-dir", str(state), "--port", "18300", "--no-build"]
            argv += ["--doc", "ms=본문:main.tex", "--doc", "en=영문:en.tex", "--doc", "notes=메모:notes.md", *extra]
            return server.configure_run(server.build_arg_parser().parse_args(argv), DEFAULT_ACCESS)

        got = configure("--pair", "ms=en")
        assert not isinstance(got, StartupRefused), got
        self.assertEqual(got.config.pairs, (PairDecl("ms", "en"),))
        refused = configure("--pair", "ms=notes")
        self.assertIsInstance(refused, StartupRefused)
        self.assertIn("--pair ms=notes", refused.message)
        none = configure()
        assert not isinstance(none, StartupRefused), none
        self.assertEqual(none.config.pairs, ())


def test_typst_registration(tmp_path: Path) -> None:
    """An explicit main or document root selects Typst and preserves LaTeX detection priority."""
    main = tmp_path / "body.typ"
    main.write_text("= Heading")
    for name in (None, main.name):
        run = serve_documents.pick_documents(tmp_path, [], name)
        assert isinstance(run, RunDocuments) and run.docs and run.docs[0]["kind"] == "typst"
    tex = tmp_path / "main.tex"
    tex.write_text(TEX)
    assert serve_documents.detect_main(tmp_path) == tex
    docs = serve_documents.make_docs(
        ["a=A:main.tex", "b=B:.::body.typ"], tmp_path, RunPaths(tmp_path, tex, tmp_path / "state")
    )
    assert isinstance(docs, list)
    assert docs[1].has_line_map and docs[1].takes_suggestions and docs[1].takes_line_pins
    assert docs[1].builds_from_source and not docs[1].shows_revisions
    parsed = serve_documents.parse_docs(["a=A:main.tex", "b=B:body.typ"], tmp_path)
    assert isinstance(parsed, list)
    assert isinstance(serve_documents.parse_pairs(["a=b"], parsed), serve_documents.PairNotLatex)


@pytest.fixture
def office(tmp_path: Path) -> Path:
    """A manuscript folder with one small document of each paragraph format, and a LaTeX one."""
    (tmp_path / "main.tex").write_text(TEX)
    for name, raw in (("a.hwp", hwp(["글"])), ("b.HWPX", hwpx(["글"])), ("c.docx", docx("글"))):
        (tmp_path / name).write_bytes(raw)
    return tmp_path


def test_hwp_and_word_documents_are_registered_by_suffix(office: Path) -> None:
    """.hwp and .hwpx (any case) are the kind hwp and .docx is word; their build root is the folder that holds them."""
    specs = serve_documents.parse_docs(["a=가:a.hwp", "b=나:b.HWPX", "c=다:c.docx"], office)
    assert isinstance(specs, list)
    assert [(spec["kind"], spec["src"], spec["main"].name) for spec in specs] == [
        ("hwp", office, "a.hwp"),
        ("hwp", office, "b.HWPX"),
        ("word", office, "c.docx"),
    ]


@pytest.mark.parametrize(
    ("name", "raw", "words"),
    [
        ("locked.hwp", hwp(["글"], flags=3), "password"),
        ("copy.hwp", hwp(["글"], flags=5), "distribution copy"),
        ("cut.docx", docx("글")[:200], "damaged"),
        ("empty.hwpx", b"", "damaged"),
        ("old.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", ".docx"),
    ],
    ids=["password", "distribution", "cut", "empty", "old-word"],
)
def test_a_document_that_cannot_be_read_is_refused_at_startup_with_the_reason(
    office: Path, name: str, raw: bytes, words: str
) -> None:
    """A password, a distribution copy, damage and the old Word format are said before anything is served."""
    (office / name).write_bytes(raw)
    refused = serve_documents.pick_documents(office, ["x=문서:" + name], None)
    assert isinstance(refused, StartupRefused)
    assert words in refused.message and name in refused.message


@pytest.mark.parametrize("name", ["~$port.docx", "~$notes.txt"])
def test_a_lock_file_is_refused_as_one_at_startup(office: Path, name: str) -> None:
    """Word writes it beside an open document. Served as text it would show a user's name and never the document."""
    (office / name).write_bytes(b"alice")
    refused = serve_documents.pick_documents(office, ["x=문서:" + name], None)
    assert isinstance(refused, StartupRefused)
    assert "%s is not the document" % name in refused.message and "damaged" not in refused.message


def test_a_paragraph_document_takes_no_build_root_no_pair_and_no_main(office: Path) -> None:
    """`::` and --pair are for LaTeX, and --main names the --doc form instead of building the file as LaTeX."""
    assert isinstance(serve_documents.parse_docs(["a=가:.::a.hwp"], office), serve_documents.DocExtendedWrongKind)
    specs = serve_documents.parse_docs(["m=본문:main.tex", "c=다:c.docx"], office)
    assert isinstance(specs, list)
    assert isinstance(serve_documents.parse_pairs(["m=c"], specs), serve_documents.PairNotLatex)
    for name in ("a.hwp", "b.HWPX", "c.docx"):
        refused = serve_documents.pick_documents(office, [], name)
        assert isinstance(refused, StartupRefused) and refused.message.endswith("--doc <key>=<name>:" + name)
