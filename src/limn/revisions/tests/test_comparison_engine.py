"""The engine a comparison is made with: what the manuscript asks for, what the cache keys on, and real builds in the sandbox.

Run: uv run pytest src/limn/revisions/tests/test_comparison_engine.py
"""

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from limn.revisions import comparison, comparison_spec, execution, git_service, refusal_values
from limn.revisions.answer import revision_failure_text
from limn.revisions.scope import PinScope
from limn.security.access import LOCAL_ACTOR

from helpers import Base, needs_tex, needs_tex_files, ps, revision_spec
from helpers_access import join_revision_workers
from helpers_authority import post_authority

TOOLS = ("bwrap", "latexdiff", "latexmk", "xelatex", "pdftotext")
DOC = "\\documentclass{article}\n%s\n\\begin{document}\n%s\n\\end{document}\n"
KOREAN = "\\usepackage{fontspec}\n\\setmainfont{%s}"  # a font by name; with a file's name TeX's own tree is read
XELATEX = "% !TEX program = xelatex\n"


class CommittedManuscript(Base):
    """A manuscript folder in a Git repository of its own."""

    def setUp(self):
        """An empty repository around the manuscript folder."""
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git not available")
        self.repo = self.src.parent
        self.git("init", "--quiet")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "T")

    def git(self, *args: str) -> str:
        """What git prints for args in the repository."""
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout

    def commit(self, text: str, **files: str) -> str:
        """Commit text as the main file, and files by their names (rc: .latexmkrc); the commit."""
        self.main.write_text(text, encoding="utf-8")
        for name, content in files.items():
            (self.src / {"rc": ".latexmkrc", "plain_rc": "latexmkrc"}[name]).write_text(content, encoding="utf-8")
        self.git("add", "ms")
        self.git("commit", "--quiet", "-m", "x")
        return self.git("rev-parse", "HEAD").strip()

    def spec(self, commit: str) -> comparison.RevisionSpec:
        """The comparison of commit, which must be one."""
        spec = revision_spec(commit)
        assert isinstance(spec, comparison.RevisionSpec), spec
        return spec

    def compare(self, commit: str) -> tuple[comparison.ComparisonBuilt | comparison.BuildFailure, Path]:
        """The outcome of the real build of commit's comparison, and its job folder."""
        job = Path(tempfile.mkdtemp(prefix="job-", dir=self.repo))
        return execution.revision_compile(self.spec(commit), job, 60), job

    def reworded(
        self, preamble: str, body: str = "The %s here."
    ) -> tuple[comparison.ComparisonBuilt | comparison.BuildFailure, Path]:
        """compare() of a commit that changes oldword to newword in body, which has one place for it."""
        magic = XELATEX if preamble.startswith(XELATEX) else ""
        preamble = preamble.removeprefix(XELATEX)
        self.commit(magic + DOC % (preamble, body % "oldword"))
        return self.compare(self.commit(magic + DOC % (preamble, body % "newword")))


class AskedEngine(CommittedManuscript):
    """What a comparison's identity says of the engine."""

    def test_the_new_side_says_which_engine_and_the_key_holds_it(self):
        """The commit's own files count, not the folder's or the old side's: the comparison has the new side's preamble. The
        dot-named latexmkrc is the one latexmk reads when both are there. The same commits with another engine are another
        cache entry, so neither a PDF nor a kept failure of one engine answers for the other."""
        first = self.commit(DOC % ("", "one"))
        second = self.commit(XELATEX + DOC % ("", "two"))
        third = self.commit(XELATEX + DOC % ("", "three"), plain_rc="$pdf_mode = 1;\n")
        fourth = self.commit(XELATEX + DOC % ("", "four"), rc="$pdf_mode = 4;\n")
        self.assertIsInstance(revision_spec(first), refusal_values.NoParent)
        asked = [self.spec(sha).asked_engine for sha in (second, third, fourth)]
        self.assertEqual(asked, ["xelatex", "pdflatex", "lualatex"])
        spec = self.spec(second)
        keys = {
            comparison.comparison_key(spec.repo, spec.source, spec.main, spec.base, spec.head, asked=engine)
            for engine in (None, "pdflatex", "xelatex")
        }
        self.assertEqual(len(keys), 2)
        self.assertIn(spec.key, keys)

    def test_a_pins_comparison_asks_the_old_side(self):
        """Its new side is the old one with the pin's blocks in it, so the engine line of the commit is not in it."""
        self.commit(XELATEX + DOC % ("", "one"))
        head = self.commit(DOC % ("", "two"))
        self.assertIsNone(self.spec(head).asked_engine)
        part = PinScope(1, "pin", "changes", 1, 1, (("ms/main.tex", "ms/main.tex", 6, 1, 5, 1),))
        with mock.patch.object(comparison_spec, "revision_pin_scope", return_value=part):
            spec = revision_spec(head, 1)
        assert isinstance(spec, comparison.RevisionSpec), spec
        self.assertEqual(spec.asked_engine, "xelatex")

    def test_the_answer_is_read_from_git_once_for_a_history(self):
        """The status is asked for every second while a comparison is made."""
        self.commit(DOC % ("", "one"))
        head = self.commit(XELATEX + DOC % ("", "two"))
        self.spec(head)
        with mock.patch.object(comparison_spec, "engine_of_commit", side_effect=AssertionError("read again")):
            self.assertEqual(self.spec(head).asked_engine, "xelatex")


class FailureTexts(unittest.TestCase):
    """What a person reads when no engine gives a comparison."""

    def test_a_missing_font_is_named_and_a_long_list_cut(self):
        """The reason stays compile_failed, which the viewer and agents know."""
        text, reason = revision_failure_text(comparison.FontsMissing(("Acme Batang",)))
        self.assertIn(": Acme Batang.", text)
        self.assertEqual(reason, "compile_failed")
        self.assertIn(": a, b, c, ….", revision_failure_text(comparison.FontsMissing(("a", "b", "c", "d")))[0])

    def test_a_manuscript_for_lualatex_is_told_so(self):
        """Not that the compile failed, which would send the person looking for a mistake."""
        text, reason = revision_failure_text(refusal_values.LuaNeeded())
        self.assertIn("LuaLaTeX", text)
        self.assertEqual(reason, "compile_failed")


class ComparisonBuilds(CommittedManuscript):
    """Real comparisons in the sandbox."""

    def words(self, job: Path) -> str:
        """The text of a finished comparison."""
        return subprocess.check_output(["pdftotext", str(job / "revision.pdf"), "-"], text=True)

    @needs_tex(*TOOLS)
    def test_a_manuscript_only_xelatex_sets_is_compared_with_it(self):
        """fontspec stops pdfLaTeX, so a Korean manuscript with a font of its own had no comparison at all. It has one with
        both words, whether or not it says which engine it needs, and the status names the engine."""
        needs_tex_files(self, "fontspec.sty", "UnBatang.ttf")
        for magic in ("", XELATEX):
            with self.subTest(magic=magic):
                built, job = self.reworded(magic + KOREAN % "UnBatang.ttf", "한글 문장에 %s 있다.")
                assert isinstance(built, comparison.ComparisonBuilt), built
                self.assertEqual(built.engine, "xelatex")
                text = self.words(job)
                for word in ("한글", "oldword", "newword"):
                    self.assertIn(word, text)

    @needs_tex(*TOOLS)
    def test_a_manuscript_pdflatex_sets_keeps_it(self):
        """Nothing asks for another engine, or a latexmkrc asks for pdfLaTeX."""
        built, job = self.reworded("")
        assert isinstance(built, comparison.ComparisonBuilt), built
        self.assertEqual(built.engine, "pdflatex")
        self.assertIn("newword", self.words(job))

    @needs_tex(*TOOLS)
    def test_a_manuscript_that_asks_for_xelatex_and_needs_pdflatex_is_compared(self):
        """An engine line copied from another paper: the comparison pdfLaTeX gives is not lost to it."""
        stops = "\\usepackage{iftex}\n\\RequirePDFTeX"
        built, _ = self.reworded(XELATEX + stops)
        assert isinstance(built, comparison.ComparisonBuilt), built
        self.assertEqual(built.engine, "pdflatex")

    @needs_tex(*TOOLS)
    def test_a_font_the_server_has_not_is_named(self):
        """XeLaTeX goes on without the font and leaves out every letter in it, so there is no comparison to show. When no
        text is set in the font the comparison is whole and comes with the font named in a warning."""
        needs_tex_files(self, "fontspec.sty")
        built, _ = self.reworded(KOREAN % "Acme Myeongjo", "한글 문장에 %s 있다.")
        self.assertEqual(built, comparison.FontsMissing(("Acme Myeongjo",)))
        built, _ = self.reworded("\\usepackage{fontspec}\n\\newfontfamily\\acme{Acme Myeongjo}")
        assert isinstance(built, comparison.ComparisonBuilt), built
        self.assertTrue(any("Acme Myeongjo" in note for note in built.warnings), built.warnings)

    @needs_tex(*TOOLS)
    def test_a_manuscript_only_lualatex_sets_is_told_so(self):
        """It is neither run with LuaLaTeX, which would run its Lua, nor called a mistake of the manuscript."""
        with mock.patch.object(git_service, "revision_exec", wraps=git_service.revision_exec) as ran:
            built, _ = self.reworded("\\usepackage{iftex}\n\\RequireLuaTeX")
        self.assertEqual(built, refusal_values.LuaNeeded())
        self.assertFalse([call for call in ran.call_args_list if "lua" in " ".join(call.args[0]).lower()])

    @needs_tex(*TOOLS)
    def test_the_pages_before_xelatex_gave_up_are_no_comparison(self):
        """XeTeX writes a PDF of the pages it had when it stops at its hundredth error, where pdfTeX writes none: the change
        on the next page would be missing without a word."""
        errors = "First page.\\clearpage\n" + "\\nosuchcommand\n\n" * 101
        built, job = self.reworded(XELATEX, errors + "\\clearpage The %s.")
        self.assertEqual(built, refusal_values.StepFailed("compile_failed"))
        self.assertFalse((job / "revision.pdf").exists())

    @needs_tex(*TOOLS)
    def test_a_long_marked_passage_of_xecjk_breaks_into_lines(self):
        """xeCJK turned a struck-out or underlined passage into one line, which ran off the paper: most of the deleted text
        was not to be seen."""
        needs_tex_files(self, "xeCJK.sty", "ctexhook.sty", "UnBatang.ttf")
        passage = "이 문장은 비교에서 지워지는 긴 글이어서 여러 줄에 걸쳐 이어진다. " * 6
        doc = DOC % ("\\usepackage{xeCJK}\n\\setCJKmainfont{UnBatang.ttf}", "앞 문단.\n\n%s\n\n뒤 문단.")
        self.commit(doc % passage)
        built, job = self.compare(self.commit(doc % "짧은 글."))
        assert isinstance(built, comparison.ComparisonBuilt), built
        boxes = subprocess.check_output(["pdftotext", "-bbox", str(job / "revision.pdf"), "-"], text=True)
        page = re.search(r'<page width="([\d.]+)"', boxes)
        assert page is not None, boxes
        ends = [float(x) for x in re.findall(r'<word [^>]*xMax="([\d.]+)"', boxes)]
        self.assertLess(max(ends), float(page[1]))
        self.assertEqual("".join(self.words(job).split()).count("여러줄에걸쳐이어진다"), 6)

    @needs_tex(*TOOLS)
    def test_xelatex_reads_and_runs_nothing_outside_the_manuscript(self):
        """The same bounds as pdfLaTeX's: no program is started, and a file outside the work folder is refused to TeX's
        reader and to the PDF writer behind XeTeX, which reads files a \\special names."""
        (self.repo / "outside.txt").write_text("outsidewords")
        body = (
            "\\immediate\\write18{touch ran}\n"
            "\\newread\\f \\openin\\f=/etc/fonts/fonts.conf \\ifeof\\f REFUSED\\else OPENED\\fi\\closein\\f\n"
            "\\openin\\f=/work/old/main.tex \\ifeof\\f REFUSED\\else OPENED\\fi\n"
            "\\special{pdf:fstream @leak (/etc/fonts/fonts.conf)}\\special{pdf:put @catalog << /Leak @leak >>}\n"
            "The %s."
        )
        built, job = self.reworded(XELATEX, body)
        if isinstance(built, comparison.ComparisonBuilt):
            self.assertEqual(built.engine, "xelatex")
            text = self.words(job)
            self.assertEqual((text.count("REFUSED"), text.count("OPENED")), (2, 0))
            self.assertNotIn(b"/Leak", (job / "revision.pdf").read_bytes())
        else:
            self.fail(built)


class SandboxCommand(CommittedManuscript):
    """XeLaTeX gets no wider sandbox than pdfLaTeX."""

    def test_only_the_engine_switch_differs(self):
        """Every bwrap argument, bound folder and variable of the two engines' runs is the same, and so are latexmk's other
        switches. test_revisions pins pdfLaTeX's byte for byte."""
        self.commit(DOC % ("", "one"))
        spec = self.spec(self.commit(DOC % ("", "two")))
        work = self.repo / "work"
        with mock.patch.object(shutil, "which", side_effect=lambda name, *a, **k: "/usr/limn-test-sandbox/" + name):
            commands = [
                execution.revision_sandbox(work, spec.main.parent, "latexmk", execution.build_switches(engine))
                for engine in ("pdflatex", "xelatex")
            ]
        pdf, xe = commands
        assert isinstance(pdf, list) and isinstance(xe, list), commands
        self.assertEqual([arg for arg in pdf if arg != "-pdf"], [arg for arg in xe if arg != "-pdfxe"])
        for switch in ("-norc", "-no-shell-escape", "--unshare-all", "--clearenv"):
            self.assertIn(switch, xe)


class StoredStatus(CommittedManuscript):
    """What POST and GET /api/revision-build say of a comparison XeLaTeX made."""

    def test_the_stored_engine_is_answered(self):
        """A comparison XeLaTeX made is "ready" with engine xelatex, from the store and in later answers."""
        self.commit(DOC % ("", "one"))
        head = self.commit(DOC % ("", "two"))

        def built(spec, jobdir, timeout):
            """A build that XeLaTeX finished."""
            (jobdir / "revision.pdf").write_bytes(b"%PDF-1.4\n")
            return comparison.ComparisonBuilt([], "xelatex")

        with mock.patch.object(execution, "revision_compile", side_effect=built):
            authority = post_authority(ps.APP.revision_requests, dict(LOCAL_ACTOR), "revision-build", ps.APP.docs[0])
            ps.APP.revision_requests.start(ps.APP.docs[0], head, authority=authority)
            join_revision_workers(self)
        body = ps.APP.revision_requests.status(ps.APP.docs[0], head)
        self.assertEqual((body["state"], body["engine"]), ("ready", "xelatex"))


if __name__ == "__main__":
    unittest.main()
