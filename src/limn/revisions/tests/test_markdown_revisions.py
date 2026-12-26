"""The changes view of a Markdown document (ADR-0025; docs/handbook/api.md §변경 보기와 비교 PDF): the Git history of its
own file alone, the source diff of those commits with a pin's own hunks, and no comparison PDF.

A LaTeX main and a Markdown document sit in one folder of a real temporary repository, with commits that touch one of
the files or both, so each history answers exactly which commits touched its own files: the LaTeX document's suffix
pathspec never names the .md, and the Markdown document's file list never names the .tex. The Markdown file has a lone
CR before the pinned line, so a pin, whose lines a lone CR ends too, sits one line below git's number for the same text.
No --doc suffix chooses the Markdown kind yet, so the document is made directly.

Run: uv run pytest -q src/limn/revisions/tests/test_markdown_revisions.py
"""

import shutil
from unittest import mock

from limn.platform.git import run_git
from limn.revisions import window_service
from limn.runtime.documents import Doc

from helpers import ps
from helpers_access import AccessBase

FILLER = "".join("Filler %d.\n" % i for i in range(1, 11))
# Line 3 holds a lone CR: Limn makes it lines 3 and 4, git keeps one line, so from there on a pin's line number is
# git's plus one ("Beta line." is pin line 7, git line 6).
PLAN = "# Plan\n\nIntro.\rAfter a lone CR.\n\nAlpha line.\nBeta line.\n\n" + FILLER + "\nOmega line.\n"


class MarkdownHistory(AccessBase):
    """ms (LaTeX, main.tex) and nt (Markdown, plan.md) in the manuscript folder, committed in order: everything
    (initial), an edit of two separate lines of plan.md (markdown edit), an edit of main.tex (latex edit), and one
    commit that edits both - a line added at the end of each file (mixed edit)."""

    def setUp(self):
        """Serve ms and nt over one folder and make the four commits."""
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git not available")
        self.md = self.src / "plan.md"
        self.md.write_text(PLAN, encoding="utf-8")
        self.nt = Doc("nt", "계획", "markdown", self.src, self.md, paths=ps.APP.C.paths)
        ps.APP.set_docs([Doc("ms", "본문", "tex", self.src, self.main, paths=ps.APP.C.paths), self.nt])
        self.addCleanup(ps.APP.set_docs, None)
        self.git("init", "--quiet", "-b", "main")
        self.git("config", "user.email", "alice@example.com")
        self.git("config", "user.name", "Alice")
        self.commits = {"initial": self.commit("initial", ".")}
        self.md.write_text(
            PLAN.replace("Beta line.", "Beta line, reworded.").replace("Omega line.", "Omega line, reworded."),
            encoding="utf-8",
        )
        self.commits["markdown edit"] = self.commit("markdown edit", "plan.md")
        self.main.write_text(self.main.read_text(encoding="utf-8") + "% latex edit\n", encoding="utf-8")
        self.commits["latex edit"] = self.commit("latex edit", "main.tex")
        self.md.write_text(self.md.read_text(encoding="utf-8") + "Coda line.\n", encoding="utf-8")
        self.main.write_text(self.main.read_text(encoding="utf-8") + "% mixed edit\n", encoding="utf-8")
        self.commits["mixed edit"] = self.commit("mixed edit", ".")

    def git(self, *args):
        """Run a fixture git command in the manuscript folder; its stdout, stripped."""
        done = run_git(list(args), self.src, 10)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def commit(self, subject, rel):
        """Commit rel (a path or '.') with subject; the new commit's full id."""
        self.git("add", rel)
        self.git("commit", "--quiet", "-m", subject)
        return self.git("rev-parse", "HEAD")

    def subjects(self, doc):
        """The subjects of GET /api/revisions?doc=<doc>, newest first."""
        code, body = self.call("GET", "/api/revisions?doc=" + doc)
        self.assertEqual(code, 200, body)
        return [r["subject"] for r in body["revisions"]]

    def diff(self, doc, commit, pin=None):
        """GET /api/revision-diff for doc and commit (and pin): (status, body)."""
        path = "/api/revision-diff?doc=%s&commit=%s" % (doc, commit)
        return self.call("GET", path + ("" if pin is None else "&pin=%d" % pin))

    def test_each_document_lists_only_the_commits_of_its_own_files(self):
        """A commit that touched only plan.md is in the Markdown document's history and not in the LaTeX document's; a
        commit that touched only main.tex the other way round. A commit that touched both is in both, and both start
        from the commit that added both."""
        self.assertEqual(self.subjects("nt"), ["mixed edit", "markdown edit", "initial"])
        self.assertEqual(self.subjects("ms"), ["mixed edit", "latex edit", "initial"])

    def test_a_commit_whose_subject_or_author_holds_a_line_separator_is_listed(self):
        """git ends a row of its log with LF alone, so a commit whose subject or author's name holds U+2028, U+2029 or
        U+0085 is one row of the history, its text as written."""
        self.git("config", "user.name", "Alice\u2028Kim")
        for mark in "\u2028\u2029\x85":
            self.md.write_text("line %x\n" % ord(mark), encoding="utf-8")
            self.commit("before%safter" % mark, ".")
        self.assertEqual(self.subjects("nt")[:3], ["before\x85after", "before\u2029after", "before\u2028after"])

    def test_the_rows_are_the_commits_git_lists_whatever_their_texts_hold(self):
        """A row is one commit: a carriage return in a subject or an author's name neither ends nor starts one, and a
        separator character in either moves no text into another field. The ids of the answer are those git lists for
        the file, and each text is as written."""
        self.git("config", "user.name", "Alice\r\x1fKim")
        self.md.write_text("carriage return\n", encoding="utf-8")
        self.commit("before\rafter\r\x1fmore", ".")
        code, body = self.call("GET", "/api/revisions?doc=nt")
        self.assertEqual(code, 200, body)
        self.assertEqual([r["id"] for r in body["revisions"]], self.git("rev-list", "HEAD", "--", "plan.md").split())
        newest = body["revisions"][0]
        self.assertEqual((newest["subject"], newest["author"]), ("before\rafter\r\x1fmore", "Alice\r\x1fKim"))
        self.assertEqual(newest["time"], self.git("log", "-1", "--format=%cI").strip())

    def test_a_commit_whose_texts_are_not_utf_8_is_listed(self):
        """A commit in an old encoding git cannot turn into UTF-8 does not close the history: its bytes that are not
        UTF-8 are replaced, and the rows around it are as they were."""
        self.git("config", "i18n.commitEncoding", "unknown-8bit")  # git keeps the bytes it is given under such a name
        self.md.write_text("old encoding\n", encoding="utf-8")
        self.commit("r\udce9sum\udce9", ".")
        self.assertEqual(self.subjects("nt"), ["r\ufffdsum\ufffd", "mixed edit", "markdown edit", "initial"])

    def test_the_rows_do_not_depend_on_what_the_repository_makes_git_log_print(self):
        """A repository set to print signatures or another encoding lists the same rows."""
        expected = self.subjects("nt")
        self.git("config", "log.showSignature", "true")
        self.git("config", "i18n.logOutputEncoding", "UTF-16")
        self.md.write_text("another\n", encoding="utf-8")
        self.commit("검토", ".")
        self.assertEqual(self.subjects("nt"), ["검토", *expected])

    def test_a_message_past_every_bound_takes_no_row_away(self):
        """One commit whose first paragraph is longer than all that is read of the history: it is a row like any other,
        its subject cut to 180 characters, and the rows around it are as they were."""
        expected = self.subjects("nt")
        self.md.write_text("long\n", encoding="utf-8")
        self.git("add", ".")
        message = self.src.parent / "message"
        message.write_text("가" * 300 + "x" * 5000 + "\n", encoding="utf-8")
        self.git("commit", "--quiet", "-F", str(message))
        self.md.write_text("after\n", encoding="utf-8")
        self.commit("after", ".")
        with mock.patch.object(window_service, "HISTORY_ROWS_MAX", 6000):
            self.assertEqual(self.subjects("nt"), ["after", "가" * 180, *expected])

    def test_a_message_git_does_not_cut_costs_the_texts_and_no_row(self):
        """git measures a text by its width: one without any, or with bytes that are not UTF-8, comes out whole. When
        such a message passes all that is read of the history, every commit still has its row and its time, and the
        texts are left out."""
        for message in ("\u200b" * 4000, "\udce9" * 12000):
            self.git("config", "i18n.commitEncoding", "unknown-8bit")  # git keeps the bytes it is given
            self.md.write_text("%d\n" % len(message), encoding="utf-8")
            self.commit(message, ".")
            with self.subTest(length=len(message)), mock.patch.object(window_service, "HISTORY_ROWS_MAX", 6000):
                code, body = self.call("GET", "/api/revisions?doc=nt")
                self.assertEqual(code, 200, body)
                listed = self.git("log", "--format=%H %cI", "--", "plan.md").splitlines()
                self.assertEqual(["%(id)s %(time)s" % row for row in body["revisions"]], listed)
                self.assertEqual({(row["subject"], row["author"]) for row in body["revisions"]}, {("", "")})

    def test_the_source_diff_of_a_markdown_commit_and_no_other_documents_commit(self):
        """The Markdown commit's diff names plan.md and its new lines and nothing of main.tex; each document's commit is
        not read through the other document (404 commit_not_recent)."""
        code, body = self.diff("nt", self.commits["markdown edit"])
        self.assertEqual(code, 200, body)
        self.assertIn("+++ b/plan.md", body["diff"])
        self.assertIn("+Beta line, reworded.", body["diff"])
        self.assertNotIn("main.tex", body["diff"])
        for doc, subject in (("nt", "latex edit"), ("ms", "markdown edit")):
            with self.subTest(doc=doc, subject=subject):
                code, body = self.diff(doc, self.commits[subject])
                self.assertEqual((code, body["reason"]), (404, "commit_not_recent"))

    def test_a_pin_on_markdown_lines_sees_only_its_own_hunk(self):
        """A pin on "Beta line, reworded." - pin line 7, git line 6 after the lone CR - gets that hunk alone; the Omega
        hunk of the same commit is the rest (other_diff), and the whole-commit diff is unchanged."""
        code, made = self.call(
            "POST", "/api/pin", {"doc": "nt", "file": str(self.md), "lo": 7, "hi": 7, "note": "beta"}
        )
        self.assertEqual(code, 200, made)
        code, body = self.diff("nt", self.commits["markdown edit"], made["id"])
        self.assertEqual(code, 200, body)
        scope = body["scope"]
        self.assertEqual((scope["mode"], scope["source"], scope["hunks"], scope["other"]), ("pin", "inferred", 1, 1))
        self.assertIn("+Beta line, reworded.", scope["diff"])
        self.assertNotIn("Omega", scope["diff"])
        self.assertIn("+Omega line, reworded.", scope["other_diff"])
        self.assertIn("+Omega line, reworded.", body["diff"])

    def test_a_markdown_document_has_no_comparison_pdf(self):
        """The comparison PDF routes answer a Markdown document as they answer a document without one (404
        commit_not_recent) for every commit with a parent: its own (markdown edit), the LaTeX document's (latex edit)
        and one of both (mixed edit). The last two are in the LaTeX history window the comparison is built from, so only
        the document's capability refuses them. Nothing is built or cached for it."""
        for subject in ("markdown edit", "latex edit", "mixed edit"):
            commit = self.commits[subject]
            for method, path, body in (
                ("POST", "/api/revision-build", {"commit": commit, "doc": "nt"}),
                ("GET", "/api/revision-build?doc=nt&commit=" + commit, None),
                ("GET", "/api/revision-pdf?doc=nt&commit=" + commit, None),
            ):
                with self.subTest(subject=subject, method=method, path=path):
                    code, answer = self.call(method, path, body)
                    self.assertEqual((code, answer.get("reason")), (404, "commit_not_recent"))
        self.assertFalse((self.nt.dir / "revisions").exists())
