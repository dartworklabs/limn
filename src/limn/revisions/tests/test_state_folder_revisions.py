"""A state folder inside the manuscript is no part of a document's history, committed or not.

--state-dir may stand inside the manuscript (startup warns), and its files may have been committed before anyone saw the
warning. The manuscript tree and the build copy leave that folder out; so do the change list, the source diff and the
two sides of a comparison PDF, under every name a commit may hold the folder by.

Run: uv run pytest -q src/limn/revisions/tests/test_state_folder_revisions.py
"""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from limn.administration.serve_documents import make_docs
from limn.platform.files import StateNames, state_names
from limn.platform.git import run_git
from limn.revisions import comparison, comparison_spec, execution, pathspec_service

from helpers import ps, set_config
from helpers_access import ALICE, CAROL, AccessBase, member_add
from helpers_folder_names import another_name

KEPT = "KEPT-IN-STATE"  # the text of the committed state folder's files: no answer may carry it


class CommittedStateFolder(AccessBase):
    """A manuscript repository with a LaTeX document (main.tex) and the state folder limn-state, whose files are
    committed too."""

    def setUp(self):
        """Three commits: the document, the state folder alone, and one that changes both."""
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git not available")
        self.state = self.src / "limn-state"
        self.state.mkdir()
        set_config(state=self.state)
        (self.src / "table.txt").write_text("a table\n", encoding="utf-8")
        self.git("init", "--quiet", "-b", "main")
        self.git("config", "user.email", "alice@example.com")
        self.git("config", "user.name", "Alice")
        self.first = self.commit("Documents", "main.tex", "table.txt")
        self.write_state("one")
        self.only_state = self.commit("Folder %s" % KEPT, "limn-state")
        self.append("% a last line\n")
        self.write_state("two")
        self.both = self.commit("Both", "main.tex", "limn-state")
        member_add(ps.APP.C.state, ALICE["Tailscale-User-Login"], "owner")
        member_add(ps.APP.C.state, CAROL["Tailscale-User-Login"], "viewer")

    def append(self, line):
        """main.tex with line at its end."""
        self.main.write_text(self.main.read_text(encoding="utf-8") + line, encoding="utf-8")

    def write_state(self, word):
        """Files of every kind a history or a snapshot could take from the folder."""
        self.state.mkdir(exist_ok=True)
        for name in ("notes.tex", "refs.bib", "people-old.json", "figures.pdf"):
            (self.state / name).write_text("%s %s\n" % (KEPT, word), encoding="utf-8")

    def git(self, *args):
        """Run a fixture git command in the manuscript folder; its stdout, stripped."""
        done = run_git(list(args), self.src, 10)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def commit(self, subject, *paths):
        """Commit paths; the commit's SHA-1."""
        self.git("add", "-f", *paths)
        self.git("commit", "--quiet", "-m", subject)
        return self.git("rev-parse", "HEAD")

    def assert_left_out(self):
        """The list has the document's two commits, and no answer about them carries the folder's text."""
        code, listed = self.call("GET", "/api/revisions", headers=CAROL)
        self.assertEqual((code, [row["id"] for row in listed["revisions"]]), (200, [self.both, self.first]), listed)
        for query in ("commit=%s" % self.both, "commit=%s&base=%s" % (self.both, self.first)):
            code, diff = self.call("GET", "/api/revision-diff?" + query, headers=CAROL)
            self.assertEqual(code, 200, diff)
            self.assertIn("a last line", json.dumps(diff))
            self.assertNotIn(KEPT, json.dumps(diff))
        code, refused = self.call("GET", "/api/revision-diff?commit=" + self.only_state, headers=CAROL)
        self.assertNotEqual(code, 200, refused)

    def spec(self, commit):
        """The comparison of commit, which must be one."""
        spec = comparison_spec.revision_spec(ps.APP.docs[0], commit, None, ps.APP.revision_context())
        self.assertIsInstance(spec, comparison.RevisionSpec)
        return spec

    def snapshot(self, name):
        """The files a comparison of the commit self.both writes for its new side, as text paths."""
        dest = Path(self.tmp.name) / name
        self.assertIsNone(execution.revision_snapshot(self.spec(self.both), self.both, dest))
        return {path.relative_to(dest).as_posix() for path in dest.rglob("*") if path.is_file()}

    def test_no_change_of_the_state_folder_is_listed_or_shown(self):
        """The commit of the folder alone is no commit of the document, and one of both shows the manuscript's part."""
        self.assert_left_out()

    def test_the_state_folder_named_in_another_letter_case_is_left_out_too(self):
        """--state-dir spells the folder as the disk opens it, the commit as its folder lists it."""
        with another_name(self.state, "LIMN-State", listed=False) as other:
            set_config(state=other)
            self.assert_left_out()
            self.assertEqual(self.snapshot("cased"), {"main.tex", "table.txt"})

    def test_a_folder_renamed_only_in_its_letter_case_is_left_out_of_older_commits(self):
        """Nothing on the disk spells the name the commits have: git sees no change in such a rename. The disk opens the
        folder by it, so it is the state folder's."""
        renamed = self.src / "LIMN-State"
        if not renamed.exists():
            self.skipTest("the disk holds two folders under these names")
        self.state.rename(renamed)
        set_config(state=renamed)
        self.assert_left_out()
        self.assertEqual(self.snapshot("renamed"), {"main.tex", "table.txt"})

    def commit_names(self, line, *paths):
        """A new line of history with one commit that holds main.tex's text at paths, named byte for byte as given."""
        self.git("checkout", "--quiet", "--orphan", line)
        self.git("rm", "-rq", "--cached", ".")
        self.git("config", "core.precomposeUnicode", "false")
        blob = self.git("hash-object", "-w", "main.tex")
        for path in paths:
            self.git("update-index", "--add", "--cacheinfo", "100644,%s,%s" % (blob, path))
        self.git("commit", "--quiet", "-m", line)
        self.git("config", "core.precomposeUnicode", "true")  # as `git init` sets it on macOS

    def files_listed(self, names):
        """Every file of the current line's history but those of the folder called names."""
        excludes = pathspec_service.state_excludes(self.src, names)
        listed = self.git("log", "--full-history", "--format=", "--name-only", "-z", "--", ".", *excludes)
        return set(listed.replace("\n", "\0").strip("\0").split("\0"))

    def test_a_folder_is_left_out_as_a_commit_spells_it(self):
        """An accent or a syllable may be one character in a commit and several on the disk, or the other way round, or
        each in a part of the name, and a letter of any alphabet may change its case. What stands beside the folder
        stays."""
        jamo, syllable = "\u1109\u1161\u11bc", "\uc0c1"
        cases = (
            (jamo, syllable),
            (syllable, jamo),
            ("donn\u00e9es/e\u0301tat", "donn\u00e9es/e\u0301tat"),
            ("\uf90a\uc18d", "\uf90a\uc18d"),
            ("e\u0301tat x", "\u00c9TAT X"),
            ("\u00e9t\u00e9", "\u00c9t\u00e9"),
            ("\u0434\u0430\u043d\u043d\u044b\u0435", "\u0414\u0430\u043d\u043d\u044b\u0435"),
        )
        for n, (here, committed) in enumerate(cases):
            with self.subTest(here=ascii(here), committed=ascii(committed)):
                names = StateNames((here,), any_case=True)
                beside = {"text.tex", committed + "s/a.tex", "\u4e00/a.tex", "sub/" + committed + "/a.tex"}
                self.commit_names("line%d" % n, committed + "/deep/notes.tex", *beside)
                self.assertEqual(self.files_listed(names), beside)
                self.assertTrue(names.hold(committed + "/notes.tex"))

    def test_a_name_only_a_merged_line_had_is_left_out(self):
        """A commit of a merged line keeps the name it was made with, also when the merge has no file of it."""
        names = StateNames(("\u00e9t\u00e9",), any_case=True)
        self.commit_names("trunk", "a.md")
        self.git("checkout", "--quiet", "-f", "-b", "topic")
        blob = self.git("hash-object", "-w", "main.tex")
        self.git("update-index", "--add", "--cacheinfo", "100644,%s,\u00c9t\u00e9/notes.tex" % blob)
        self.git("commit", "--quiet", "-m", "on the line")
        self.git("checkout", "--quiet", "-f", "trunk")
        self.git("merge", "--quiet", "--no-ff", "-s", "ours", "-m", "merge", "topic")
        self.assertEqual(self.files_listed(names), {"a.md"})

    def test_a_history_git_cannot_read_the_names_of_shows_nothing_of_the_folder(self):
        """When the names pass the bound, a name that may be the folder's is taken for it,
        and one that cannot be is still the manuscript's."""
        names = StateNames(("\u00e9t\u00e9",), any_case=True)
        self.commit_names("line", "\u00c9t\u00e9/notes.tex", "a.md")
        with mock.patch.object(pathspec_service, "STATE_FOLDER_FILES_MAX", 1):
            self.assertEqual(self.files_listed(names), {"a.md"})

    def test_a_snapshot_leaves_the_state_folder_out(self):
        """Neither side of a comparison holds a file of it, whatever its suffix, as the build copy does not."""
        self.assertEqual(self.snapshot("whole"), {"main.tex", "table.txt"})

    def test_a_link_committed_in_the_state_folder_does_not_stop_a_comparison(self):
        """A snapshot refuses a link in the manuscript; what the state folder holds is not looked at."""
        (self.state / "link.tex").symlink_to("notes.tex")
        self.append("% one more\n")
        self.both = self.commit("Link", "main.tex", "limn-state")
        self.assertEqual(self.snapshot("linked"), {"main.tex", "table.txt"})

    def test_a_pdf_of_a_comparison_with_the_folder_is_not_the_one_without_it(self):
        """The cache tells the two apart, and an instance with its state folder elsewhere keeps its cached PDFs."""
        spec = self.spec(self.both)
        plain = comparison.comparison_key(spec.repo, spec.source, spec.main, spec.base, spec.head)
        self.assertNotEqual(spec.key, plain)
        set_config(state=self.src.with_name("state-elsewhere"))
        elsewhere = self.spec(self.both)
        self.assertEqual((elsewhere.key, elsewhere.left_out), (plain, StateNames()))

    def test_a_merge_that_brought_a_state_file_too_keeps_its_comparison(self):
        """No snapshot copies the folder, so a version of it no listed commit holds refuses no merge its PDF."""
        self.git("checkout", "--quiet", "-b", "topic", self.first)
        self.append("% topic\n")
        self.commit("Topic", "main.tex")
        self.write_state("three")
        self.commit("Folder again", "limn-state")
        self.git("checkout", "--quiet", "-B", "main", self.first)
        self.git("merge", "--quiet", "--no-ff", "-m", "Merge topic", "topic")
        merge = self.git("rev-parse", "HEAD")
        self.write_state("four")
        self.commit("Folder once more", "limn-state")
        self.assertEqual(self.spec(merge).head, merge)

    def test_a_file_a_document_names_in_the_state_folder_has_no_history(self):
        """A figure, Markdown or text document's files are named one by one; one in the state folder is not read."""
        docs = make_docs(["ms=본문:main.tex", "nt=표:table.txt"], self.src, ps.APP.C.paths)
        self.assertIsInstance(docs, list, docs)
        for name, found in (("limn-state/figures.pdf", ""), ("table.txt", self.first)):
            _, paths = pathspec_service.revision_scope(docs[1], [docs[1].src / name])
            self.assertEqual(self.git("log", "--format=%H", "--", *paths), found, name)


class NamesOfAStateFolder(unittest.TestCase):
    """state_names: what a commit of the manuscript may call the state folder."""

    def test_a_folder_that_is_gone_keeps_the_name_it_was_given(self):
        """The spelling of the run counts, whatever stands there; a folder elsewhere has no name."""
        base = Path("/manuscript-that-is-not-here")
        self.assertEqual(state_names(base, base / "a" / "state").names, ("a/state",))
        for elsewhere in (base.with_name("state"), base, base.parent):
            self.assertEqual(state_names(base, elsewhere), StateNames())

    def test_the_letter_case_counts_where_the_disk_tells_two_folders_apart_by_it(self):
        """A folder State beside the state folder state is the manuscript's own where both can stand."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            (base / "state").mkdir()
            one_folder = (base / "STATE").exists()
            found = state_names(base, base / "state")
        self.assertEqual(found, StateNames(("state",), any_case=one_folder))
        self.assertTrue(found.hold("state/a.tex"))
        self.assertEqual(found.hold("State/a.tex"), one_folder)
        self.assertFalse(StateNames(("state",)).hold("State/a.tex"))
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            (base / "yaz\u0131lar").mkdir()  # its capital letters are an ASCII I, which no disk takes for this one
            self.assertEqual(state_names(base, base / "yaz\u0131lar").any_case, (base / "Yaz\u0131lar").exists())
        for other in ("state.tex", "states/a.tex", "a/state/b.tex"):
            self.assertFalse(found.hold(other), other)


if __name__ == "__main__":
    unittest.main()
