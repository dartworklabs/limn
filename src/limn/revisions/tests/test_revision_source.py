"""GET /api/revision-source: a browser-drawn document's own file on the two sides of a commit or of a range, which the
viewer draws and compares (docs/superpowers/specs/2026-11-05-markdown-rendered-compare.md).

A LaTeX main and a Markdown document sit in one folder of a real temporary repository. The Markdown file has a form feed
on line 3, so a side is numbered as GET /api/source numbers the current source (split_lines), not as git counts.
Each side is read only for a commit of the document's history window, under the range's rules, and nothing is written.

Run: uv run pytest -q src/limn/revisions/tests/test_revision_source.py
"""

import json
import os
import shutil
import unittest
from unittest import mock

from limn.administration.serve_documents import make_docs
from limn.documents.source import SOURCE_MAX_BYTES
from limn.platform.git import run_git
from limn.platform.text import split_lines
from limn.revisions import git_service, history_access_service
from limn.revisions.side_service import REVISION_SOURCE_MAX
from limn.revisions.source_service import git_line_starts
from limn.runtime.documents import Doc

from helpers import ps
from helpers_access import CAROL, AccessBase, member_add

PLAN = "# Plan\n\nIntro.\rAfter a lone CR.\n\nAlpha line.\nBeta line.\n"


class RevisionSource(AccessBase):
    """ms (LaTeX, main.tex) and nt (Markdown, plan.md) in one folder, committed in order: everything (initial), an edit
    of plan.md (markdown edit), an edit of main.tex (latex edit), a side line of plan.md's history (side, on a branch
    merged back), and the deletion of plan.md (deleted)."""

    def setUp(self):
        """Serve ms and nt over one folder and make the commits."""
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
        self.c = {"initial": self.commit("initial", ".")}
        self.md.write_text(PLAN.replace("Beta line.", "Beta line, reworded."), encoding="utf-8")
        self.c["markdown edit"] = self.commit("markdown edit", "plan.md")
        self.main.write_text(self.main.read_text(encoding="utf-8") + "% latex edit\n", encoding="utf-8")
        self.c["latex edit"] = self.commit("latex edit", "main.tex")

    def git(self, *args):
        """Run a fixture git command in the manuscript folder; its stdout, stripped."""
        done = run_git(list(args), self.src, 10)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def commit(self, subject, rel):
        """Commit rel (a path or '.') with subject; the new commit's full id."""
        self.git("add", "--all", rel)
        self.git("commit", "--quiet", "-m", subject)
        return self.git("rev-parse", "HEAD")

    def sides(self, commit, base=None, doc="nt"):
        """GET /api/revision-source for doc and commit (and base): (status, body)."""
        path = "/api/revision-source?doc=%s&commit=%s" % (doc, commit)
        return self.call("GET", path + ("" if base is None else "&base=" + base))

    def tree(self):
        """Every path under the state folder and the manuscript folder (git's own folder left out), with its size and
        modification time: what a read must leave as it was."""
        out = {}
        for root in (ps.APP.C.state, self.src):
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d != ".git"]
                for name in dirnames + filenames:
                    p = os.path.join(dirpath, name)
                    st = os.lstat(p)
                    out[p] = (st.st_size, st.st_mtime_ns)
        return out

    def test_the_two_sides_of_a_commit_numbered_as_the_current_source(self):
        """The commit's first parent and the commit: each side's lines are split as GET /api/source splits them (the
        lone CR ends line 3), the path is the file's repository path, and base is the parent."""
        code, body = self.sides(self.c["markdown edit"])
        self.assertEqual(code, 200, body)
        self.assertEqual(
            (body["id"], body["base"], body["path"]), (self.c["markdown edit"], self.c["initial"], "plan.md")
        )
        self.assertEqual(body["old"]["lines"], split_lines(PLAN))
        self.assertEqual(body["new"]["lines"][6], "Beta line, reworded.")
        self.assertEqual(body["new"]["lines"][2:4], ["Intro.", "After a lone CR."])
        self.assertNotIn("merge_base", body)

    def test_a_side_says_where_gits_lines_start_when_the_two_count_apart(self):
        """A hunk counts git's lines (LF only), a side the screen's: the lone CR on line 3 makes git's line 4 the
        screen's 5, said as git_line_starts [[1, 1], [4, 5]]; one more on line 6 adds [6, 8]. A side whose line ends
        are all LF carries no map, with a form feed or U+2028 in its text too: neither ends a line for git or here."""
        code, body = self.sides(self.c["markdown edit"])
        self.assertEqual(code, 200, body)
        self.assertEqual((body["old"]["git_line_starts"], body["new"]["git_line_starts"]), ([[1, 1], [4, 5]],) * 2)
        self.md.write_text(PLAN.replace("Alpha line.", "Alpha\rline."), encoding="utf-8")
        sep = self.commit("one more lone CR", "plan.md")
        code, body = self.sides(sep)
        self.assertEqual(body["new"]["git_line_starts"], [[1, 1], [4, 5], [6, 8]])
        self.assertEqual(body["new"]["lines"][5:7], ["Alpha", "line."])
        self.md.write_text("# Plain\n\nA\x0cform feed and\u2028a separator.\nLast.\n", encoding="utf-8")
        plain = self.commit("plain", "plan.md")
        code, body = self.sides(plain)
        self.assertNotIn("git_line_starts", body["new"])
        self.assertEqual(body["new"]["lines"], ["# Plain", "", "A\x0cform feed and\u2028a separator.", "Last."])

    def test_a_root_commit_has_no_old_side_and_a_deletion_no_new_side(self):
        """The commit that added the file has no parent: base and old are null. A commit that deletes the file is in its
        history; its new side is null."""
        code, body = self.sides(self.c["initial"])
        self.assertEqual(code, 200, body)
        self.assertIsNone(body["base"])
        self.assertIsNone(body["old"])
        self.assertEqual(body["new"]["lines"], split_lines(PLAN))
        self.md.unlink()
        gone = self.commit("deleted", "plan.md")
        code, body = self.sides(gone)
        self.assertEqual(code, 200, body)
        self.assertIsNone(body["new"])
        self.assertEqual(body["old"]["lines"][6], "Beta line, reworded.")

    def test_a_range_compares_its_old_side_and_a_side_line_its_merge_base(self):
        """With base, the old side is base; a base on another line compares from the merge base and says so. An empty
        range answers the same side twice."""
        code, body = self.sides(self.c["markdown edit"], base=self.c["initial"])
        self.assertEqual(code, 200, body)
        self.assertEqual(body["base"], self.c["initial"])
        self.assertEqual(body["old"]["lines"], split_lines(PLAN))
        self.git("checkout", "--quiet", "-b", "side", self.c["initial"])
        self.md.write_text(PLAN.replace("# Plan", "# Plan, side"), encoding="utf-8")
        side = self.commit("side", "plan.md")
        self.git("checkout", "--quiet", "main")
        self.git("merge", "--quiet", "--no-edit", "-m", "merge side", "side")
        code, body = self.sides(self.c["markdown edit"], base=side)
        self.assertEqual(code, 200, body)
        self.assertEqual((body["base"], body["merge_base"]), (self.c["initial"], self.c["initial"]))
        code, body = self.sides(self.c["markdown edit"], base=self.c["markdown edit"])
        self.assertEqual(code, 200, body)
        self.assertEqual(body["old"], body["new"])

    def test_a_range_has_no_sides_when_both_its_lines_dropped_the_text_of_their_merge_base(self):
        """Main's edit is in no row of the history: two branches merged it and kept their own text. It is the merge base
        of what they wrote afterwards, and is not read as the old side."""
        text = PLAN + "\nGamma line.\n\nDelta line.\n\nEpsilon line.\n\nZeta line.\n"  # edits far enough apart to merge
        self.md.write_text(text, encoding="utf-8")
        self.commit("a longer plan", "plan.md")
        start = self.git("rev-parse", "HEAD")
        self.md.write_text(text.replace("Intro.", "SECRET-ON-MAIN"), encoding="utf-8")
        dropped = self.commit("main edit", "plan.md")
        ends = []
        for name, line in (("one", "Gamma line."), ("two", "Zeta line.")):
            self.git("checkout", "--quiet", "-b", name, start)
            self.git("merge", "--quiet", "--no-ff", "-s", "ours", "-m", "keep the text of " + name, dropped)
            self.md.write_text(text.replace(line, line + " Again."), encoding="utf-8")
            ends.append(self.commit(name, "plan.md"))
        self.git("merge", "--quiet", "--no-ff", "-m", "merge one", "one")
        self.git("checkout", "--quiet", "-B", "main")
        rows = [row["id"] for row in self.call("GET", "/api/revisions?doc=nt")[1]["revisions"]]
        self.assertTrue(set(ends).issubset(rows))
        self.assertNotIn(dropped, rows)
        self.assertEqual(self.git("merge-base", *ends), dropped)
        for query in ("", "&images=1"):
            code, body = self.sides(ends[1], base=ends[0] + query)
            self.assertEqual((code, body.get("reason")), (404, "commit_not_recent"), body)

    def test_a_range_from_a_merge_base_without_the_document_has_no_old_side(self):
        """Main deleted the plan and two branches merged that, each keeping its own: where they parted there is no text
        to give, so the range has its new side alone."""
        text = PLAN + "\nGamma line.\n\nDelta line.\n\nEpsilon line.\n\nZeta line.\n"
        self.md.write_text(text, encoding="utf-8")
        start = self.commit("a longer plan", "plan.md")
        self.md.unlink()
        gone = self.commit("delete the plan", "plan.md")
        ends = []
        for name, line in (("one", "Gamma line."), ("two", "Zeta line.")):
            self.git("checkout", "--quiet", "-b", name, start)
            self.git("merge", "--quiet", "--no-ff", "-s", "ours", "-m", "keep the plan of " + name, gone)
            self.md.write_text(text.replace(line, line + " Again."), encoding="utf-8")
            ends.append(self.commit(name, "plan.md"))
        self.git("checkout", "--quiet", "-B", "both")
        # Both added the file as their merge base sees it, so the lines are joined by hand.
        self.git("merge", "--quiet", "--no-ff", "--no-commit", "-s", "ours", "one")
        both = text.replace("Gamma line.", "Gamma line. Again.").replace("Zeta line.", "Zeta line. Again.")
        self.md.write_text(both, encoding="utf-8")
        self.commit("merge one", "plan.md")
        self.git("checkout", "--quiet", "-B", "main")
        rows = [row["id"] for row in self.call("GET", "/api/revisions?doc=nt")[1]["revisions"]]
        self.assertTrue(set(ends).issubset(rows))
        self.assertNotIn(gone, rows)
        code, body = self.sides(ends[1], base=ends[0])
        self.assertEqual((code, body.get("merge_base"), body.get("old")), (200, gone, None), body)
        self.assertIn("Zeta line. Again.", body["new"]["lines"])

    def test_a_merge_the_list_leaves_out_has_its_first_parent_as_the_old_side(self):
        """A branch merged while main left the file alone: the list names only its commit, the merge still has two sides."""
        self.git("checkout", "--quiet", "-b", "topic")
        self.md.write_text(PLAN.replace("# Plan", "# Plan, merged"), encoding="utf-8")
        self.commit("topic", "plan.md")
        self.git("checkout", "--quiet", "main")
        self.git("merge", "--quiet", "--no-ff", "-m", "Merge pull request #5 from lab/topic", "topic")
        merge = self.git("rev-parse", "HEAD")
        rows = self.call("GET", "/api/revisions?doc=nt")[1]["revisions"]
        self.assertNotIn(merge, [row["id"] for row in rows])
        code, body = self.sides(merge)
        self.assertEqual(code, 200, body)
        self.assertEqual((body["id"], body["base"]), (merge, self.c["latex edit"]))
        self.assertEqual((body["old"]["lines"][0], body["new"]["lines"][0]), ("# Plan", "# Plan, merged"))
        code, body = self.sides(merge, base=self.c["initial"])  # a range's ends stay the list's
        self.assertEqual((code, body.get("reason")), (404, "commit_not_recent"))

    def test_a_merge_git_could_not_judge_is_unreadable_until_it_can(self):
        """A read that timed out says nothing about the merge: 404 diff_unreadable, not a commit of no history, and the
        next request asks git again."""
        self.git("checkout", "--quiet", "-b", "topic")
        self.md.write_text(PLAN.replace("# Plan", "# Plan, merged"), encoding="utf-8")
        self.commit("topic", "plan.md")
        self.git("checkout", "--quiet", "main")
        self.git("merge", "--quiet", "--no-ff", "-m", "Merge pull request #5 from lab/topic", "topic")
        merge = self.git("rev-parse", "HEAD")
        real = history_access_service.git

        def slow(args, *rest):
            """git, whose diff times out."""
            return (None, "", "") if args[0] == "diff" else real(args, *rest)

        with mock.patch.object(history_access_service, "git", slow):
            code, body = self.sides(merge)
        self.assertEqual((code, body.get("reason")), (404, "diff_unreadable"), body)
        self.assertEqual(self.sides(merge)[0], 200)

    def test_a_parent_git_could_not_read_is_no_first_commit(self):
        """base and old are null for the first commit only: a commit whose parents could not be read is refused as
        unreadable, not shown as if it had made the document."""
        told = self.sides(self.c["markdown edit"])
        self.assertIsNotNone(told[1]["base"])
        real = git_service.git

        def slow(args, *rest):
            """git, which cannot list a commit's parents."""
            return (None, "", "") if "--parents" in args else real(args, *rest)

        with mock.patch.object(git_service, "git", slow):
            code, body = self.sides(self.c["markdown edit"])
        self.assertEqual((code, body.get("reason")), (404, "diff_unreadable"), body)
        self.assertEqual(self.sides(self.c["markdown edit"]), told)
        self.assertIsNone(self.sides(self.c["initial"])[1]["base"])

    def test_a_merge_that_dropped_an_unlisted_edit_has_no_sides(self):
        """The old side would be an edit of main the list does not hold: neither its text nor the merge is read."""
        text = self.md.read_text(encoding="utf-8")
        self.git("checkout", "--quiet", "-b", "topic")
        self.md.write_text(text.replace("# Plan", "# Plan, merged"), encoding="utf-8")
        self.commit("topic", "plan.md")
        self.git("checkout", "--quiet", "main")
        self.md.write_text(text.replace("Alpha line.", "SECRET-ON-MAIN"), encoding="utf-8")
        dropped = self.commit("main edit", "plan.md")
        self.git("merge", "--quiet", "--no-ff", "--no-commit", "topic")
        self.git("checkout", "topic", "--", "plan.md")
        self.git("commit", "--quiet", "-m", "Merge pull request #6 from lab/topic")
        for commit in (dropped, self.git("rev-parse", "HEAD")):
            code, body = self.sides(commit)
            self.assertEqual((code, body.get("reason")), (404, "commit_not_recent"), body)

    def test_only_commits_of_this_documents_window_are_read(self):
        """The LaTeX document's commit is not in the Markdown document's window; an unknown SHA-1 neither; a malformed
        commit or base is 400 bad_commit; a base after the head is the range's refusal."""
        for commit in (self.c["latex edit"], "f" * 40):
            with self.subTest(commit=commit):
                code, body = self.sides(commit)
                self.assertEqual((code, body.get("reason")), (404, "commit_not_recent"))
        for query in ("commit=zz", "commit=%s&base=HEAD" % self.c["markdown edit"]):
            with self.subTest(query=query):
                code, body = self.call("GET", "/api/revision-source?doc=nt&" + query)
                self.assertEqual((code, body.get("reason")), (400, "bad_commit"))
        code, body = self.sides(self.c["initial"], base=self.c["markdown edit"])
        self.assertEqual((code, body.get("reason")), (422, "base_after_head"))

    def test_a_document_the_browser_does_not_draw_has_no_sides(self):
        """A LaTeX document answers as a document without them (404 commit_not_recent), for its own commit too."""
        code, body = self.sides(self.c["latex edit"], doc="ms")
        self.assertEqual((code, body.get("reason")), (404, "commit_not_recent"))

    def test_a_side_too_large_or_not_utf8_or_a_link_carries_no_lines(self):
        """A side over the limit says its size and the limit and sends no lines; bytes that are not UTF-8 and a symlink
        at the file's path are named; the other side still comes."""
        self.assertEqual(REVISION_SOURCE_MAX, SOURCE_MAX_BYTES)
        self.md.write_bytes(b"a" * (REVISION_SOURCE_MAX + 1))
        big = self.commit("big", "plan.md")
        code, body = self.sides(big)
        self.assertEqual(code, 200, body)
        self.assertEqual(
            body["new"], {"reason": "source_too_large", "bytes": REVISION_SOURCE_MAX + 1, "limit": REVISION_SOURCE_MAX}
        )
        self.assertIn("lines", body["old"])
        self.md.write_bytes(b"\xff\xfe not utf-8\n")
        bad = self.commit("latin", "plan.md")
        code, body = self.sides(bad)
        self.assertEqual(body["new"], {"reason": "source_not_utf8"})
        self.md.unlink()
        os.symlink("main.tex", self.md)
        link = self.commit("link", "plan.md")
        code, body = self.sides(link)
        self.assertEqual(code, 200, body)
        self.assertEqual(body["new"], {"reason": "not_a_file"})

    def test_a_side_of_exactly_the_limit_is_drawn(self):
        """A side of exactly REVISION_SOURCE_MAX bytes carries its lines: the limit is the last size read, as GET
        /api/source's. Mutation: refuse a side at the limit (size >= REVISION_SOURCE_MAX) -> source_too_large, fails."""
        self.md.write_bytes(b"a" * (REVISION_SOURCE_MAX - 1) + b"\n")
        edge = self.commit("edge", "plan.md")
        code, body = self.sides(edge)
        self.assertEqual(code, 200, body)
        self.assertEqual([len(x) for x in body["new"]["lines"]], [REVISION_SOURCE_MAX - 1])

    def test_a_side_whose_path_held_a_folder_is_not_a_file(self):
        """plan.md replaced by a folder of that name (plan.md/old.txt), then by the file again: the folder's side is
        not_a_file and nothing below the name is read (main's rule for the history, limn.revisions.pathspec_service.files_pathspec,
        keeps plan.md/old.txt out of the window too). Mutation: take any entry ls-tree names as the file (drop the mode
        and type check in _side_lines) -> the folder's object read as a blob fails as source_unreadable, fails."""
        self.md.unlink()
        (self.src / "plan.md").mkdir()
        (self.src / "plan.md" / "old.txt").write_text(WITHHELD + "\n", encoding="utf-8")
        folder = self.commit("folder", ".")
        shutil.rmtree(self.src / "plan.md")
        self.md.write_text(PLAN, encoding="utf-8")
        again = self.commit("file again", ".")
        for commit, side in ((again, "old"), (folder, "new")):
            code, body = self.sides(commit)
            self.assertEqual(code, 200, body)
            self.assertEqual(body[side], {"reason": "not_a_file"})
            self.assertNotIn(WITHHELD, json.dumps(body))
        code, body = self.sides(again)
        self.assertEqual(body["new"]["lines"], split_lines(PLAN))

    def test_a_file_whose_name_reads_as_pathspec_magic_has_its_sides(self):
        """A document file named ':plan.md' or ':(glob)*.md' (a name git would read as pathspec magic) has its two sides
        read at that very name, as the history and the source diff name it. Mutation: give ls-tree the bare path (drop
        the ':(literal)' in _side_lines) -> ':plan.md' answers old/new null and ':(glob)*.md' source_unreadable, fails."""
        for name in (":plan.md", ":(glob)*.md"):
            with self.subTest(name=name):
                md = self.src / name
                md.write_text(PLAN, encoding="utf-8")
                ps.APP.set_docs([Doc("mg", "마법", "markdown", self.src, md, paths=ps.APP.C.paths)])
                self.commit("add " + name, ".")
                md.write_text(PLAN.replace("Alpha line.", "Alpha line, magic."), encoding="utf-8")
                edit = self.commit("edit " + name, ".")
                code, body = self.sides(edit, doc="mg")
                self.assertEqual(code, 200, body)
                self.assertEqual(body["path"], name)
                self.assertEqual(body["old"], {"lines": split_lines(PLAN), "git_line_starts": [[1, 1], [4, 5]]})
                self.assertEqual(body["new"]["lines"][5], "Alpha line, magic.")

    def test_a_read_writes_nothing(self):
        """Reading both sides of a commit and of a range leaves the state and manuscript folders as they were (ADR-0027)."""
        before = self.tree()
        for base in (None, self.c["initial"]):
            code, _ = self.sides(self.c["markdown edit"], base=base)
            self.assertEqual(code, 200)
        self.assertEqual(self.tree(), before)


WITHHELD = "WITHHELD-TEXT"  # what the answers must not carry: the text of a file the change view keeps out


class RegisteredSides(AccessBase):
    """A Markdown document registered as --doc registers it (nt=계획:notes/plan.md, its folder notes the document's src),
    a committed dot-named folder .private and a plain folder other, each holding a plan.md of its own (WITHHELD); Carol is a
    viewer. After startup a folder or the file on the way is replaced by a symlink: each side GET /api/revision-source
    answers is still read at the registered path notes/plan.md, never through the link."""

    def setUp(self):
        """Commit notes/plan.md, then .private/plan.md and other/plan.md; register the document."""
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git not available")
        for folder in ("notes", ".private", "other"):
            (self.src / folder).mkdir()
        (self.src / "notes" / "plan.md").write_text(PLAN, encoding="utf-8")
        self.git("init", "--quiet", "-b", "main")
        self.git("config", "user.email", "alice@example.com")
        self.git("config", "user.name", "Alice")
        self.first = self.commit("public plan", "notes")
        for folder in (".private", "other"):
            (self.src / folder / "plan.md").write_text("# %s %s\n" % (WITHHELD, folder), encoding="utf-8")
        self.git("add", "-f", ".private", "other")
        self.git("commit", "--quiet", "-m", "private %s" % WITHHELD)
        self.register()
        member_add(ps.APP.C.state, CAROL["Tailscale-User-Login"], "viewer")

    def register(self):
        """Register nt as limn serve --doc nt=계획:notes/plan.md does."""
        docs = make_docs(["nt=계획:notes/plan.md"], self.src, ps.APP.C.paths)
        self.assertIsInstance(docs, list, docs)
        ps.APP.set_docs(docs)
        self.addCleanup(ps.APP.set_docs, None)

    git = RevisionSource.git
    commit = RevisionSource.commit

    def window(self):
        """The ids GET /api/revisions lists for nt, as Carol is answered."""
        code, body = self.call("GET", "/api/revisions?doc=nt", headers=CAROL)
        self.assertEqual(code, 200, body)
        return [row["id"] for row in body["revisions"]]

    def sides(self, commit, base=None):
        """GET /api/revision-source for nt as Carol: (status, body)."""
        q = "/api/revision-source?doc=nt&commit=%s" % commit + ("" if base is None else "&base=" + base)
        return self.call("GET", q, headers=CAROL)

    def assert_own_sides(self, ids):
        """The window is exactly ids, and every side of each commit (alone and as a range from the oldest) is read at
        notes/plan.md and quotes nothing of .private or other."""
        self.assertEqual(self.window(), ids)
        for commit in ids:
            for base in (None, ids[-1]):
                with self.subTest(commit=commit, base=base):
                    code, body = self.sides(commit, base)
                    self.assertEqual(code, 200, body)
                    self.assertEqual(body["path"], "notes/plan.md")
                    self.assertNotIn(WITHHELD, str(body))

    def link_folder(self, target):
        """Replace notes with a symlink to target (a folder name beside it)."""
        shutil.rmtree(self.src / "notes")
        os.symlink(target, self.src / "notes")

    def test_a_folder_linked_to_a_dot_named_folder_reads_the_registered_path(self):
        """notes -> .private (uncommitted, then committed as --git-pull would check it out): the window stays the
        document's own commits and no side quotes .private; the committed link's new side has no file."""
        self.link_folder(".private")
        self.assert_own_sides([self.first])
        self.git("add", "--all", "notes")
        link = self.commit("notes becomes a link", "notes")
        self.assert_own_sides([link, self.first])
        code, body = self.sides(link)
        self.assertIsNone(body["new"])
        self.assertEqual(body["old"]["lines"], split_lines(PLAN))

    def test_a_folder_linked_to_another_folder_reads_the_registered_path(self):
        """notes -> other (a plain folder whose plan.md is committed): the same - never other/plan.md."""
        self.link_folder("other")
        self.assert_own_sides([self.first])

    def test_a_file_replaced_by_a_link_is_not_a_file_on_that_side(self):
        """notes/plan.md replaced by a link to ../.private/plan.md and committed: that side is not_a_file, the old side
        the registered file's own lines."""
        md = self.src / "notes" / "plan.md"
        md.unlink()
        os.symlink("../.private/plan.md", md)
        link = self.commit("plan becomes a link", "notes")
        self.assert_own_sides([link, self.first])
        code, body = self.sides(link)
        self.assertEqual(body["new"], {"reason": "not_a_file"})
        self.assertEqual(body["old"]["lines"], split_lines(PLAN))

    def test_a_file_renamed_in_its_history_has_no_old_side_before_the_rename(self):
        """notes/plan.md removed, then draft.md renamed to it: the rename commit's old side has no file at the registered
        path (the history does not follow renames), and the draft's own commit is not in the window, so never read."""
        (self.src / "notes" / "plan.md").unlink()
        removed = self.commit("removed", "notes")
        (self.src / "draft.md").write_text("# Draft\n", encoding="utf-8")
        draft = self.commit("draft", "draft.md")
        self.git("mv", "draft.md", "notes/plan.md")
        self.git("commit", "--quiet", "-m", "rename")
        renamed = self.git("rev-parse", "HEAD")
        self.assertEqual(self.window(), [renamed, removed, self.first])
        code, body = self.sides(renamed)
        self.assertEqual(code, 200, body)
        self.assertIsNone(body["old"])
        self.assertEqual(body["new"]["lines"], ["# Draft"])
        code, body = self.sides(draft)
        self.assertEqual((code, body.get("reason")), (404, "commit_not_recent"))


class GitLineStartsAtTheEnd(unittest.TestCase):
    """git_line_starts when the last git line holds more than one screen line: no git line follows to say where it ends,
    so the line after the last (git's count + 1) starts after the last screen line, a final newline or none."""

    def test_the_last_git_line_ends_on_the_last_screen_line(self):
        cases = {
            # git: first / (empty) / A\r\rB - the screen: first / (empty) / A / (empty) / B
            "first\n\nA\r\rB\n": [[1, 1], [4, 6]],
            "first\n\nA\r\rB": [[1, 1], [4, 6]],
            "A\rB\n": [[1, 1], [2, 3]],
            "A\rB": [[1, 1], [2, 3]],
            "Intro.\nA\rB\rC": [[1, 1], [3, 5]],
            # a blank screen line before the final newline: git's one line, the screen's two
            "A\r\r\n": [[1, 1], [2, 3]],
            # the two agree to the end: no pair for it, and no map at all when nothing else differs
            "A\nB\r": [],
            "A\x0cB\nC\u2028D\x85\n": [],
            "A\n": [],
            "": [],
            # a lone CR earlier and plain lines after it: the end needs no pair of its own
            "A\rB\nC\n": [[1, 1], [2, 3]],
        }
        for text, want in cases.items():
            with self.subTest(text=text):
                self.assertEqual(git_line_starts(text), want)
