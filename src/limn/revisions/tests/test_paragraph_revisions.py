"""The changes view of a HWP or Word document (docs/handbook/api.md §두 커밋 사이 (`base`), §변경 보기와 비교 PDF): the Git
history of its own file, and a diff in git's form whose line N is paragraph N, though Git holds a binary file.

Every test commits documents made by helpers_office to a real temporary repository and reads the answers over HTTP.

Run: uv run pytest -q src/limn/revisions/tests/test_paragraph_revisions.py
"""

import os
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from unittest import mock

from limn.administration import serve_documents
from limn.platform.git import run_git
from limn.revisions import paragraph_service

import helpers_office as office
from helpers import ps
from helpers_access import AccessBase

WORDS = ["Title", "", "Alpha is first.", "", "Beta is second.", "Gamma.", "Delta.", "Epsilon.", "Omega is last."]


def hwp(*paragraphs: str) -> bytes:
    """A .hwp document of one section."""
    return office.hwp(paragraphs)


def hwpx(*paragraphs: str) -> bytes:
    """A .hwpx document of one section."""
    return office.hwpx(paragraphs)


MAKERS: dict[str, Callable[..., bytes]] = {".docx": office.docx, ".hwp": hwp, ".hwpx": hwpx}


def reworded(words: list[str], **new: str) -> list[str]:
    """words with the paragraph pN of new in the place of paragraph N, counted from 1."""
    return [new.get("p%d" % number, text) for number, text in enumerate(words, 1)]


class ParagraphRepo(AccessBase):
    """A repository in the manuscript folder that holds one HWP or Word document, served as `wd`, beside main.tex."""

    name = "paper.docx"

    def setUp(self):
        """Make the repository and serve the document from its --doc spec; the first commit holds WORDS."""
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git not available")
        self.git("init", "--quiet", "--initial-branch=main")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "user.email", "alice@example.com")
        self.git("config", "user.name", "Alice")
        self.serve(self.name)
        self.first = self.write(WORDS)

    def serve(self, name: str) -> None:
        """Serve main.tex and the document called name."""
        self.path = self.src / name
        self.path.write_bytes(MAKERS[self.path.suffix](*WORDS))
        docs = serve_documents.make_docs(["ms=본문:main.tex", "wd=문서:" + name], self.src, ps.APP.C.paths)
        assert isinstance(docs, list), docs
        self.doc = docs[1]
        ps.APP.set_docs(docs)
        self.addCleanup(ps.APP.set_docs, None)

    def git(self, *args: str) -> str:
        """Run a fixture git command in the manuscript folder; its stdout, stripped."""
        done = run_git(list(args), self.src, 20)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def commit(self, subject: str) -> str:
        """Commit everything in the folder, changed or not; the new commit's id."""
        self.git("add", "-A", ".")
        self.git("commit", "--quiet", "--allow-empty", "-m", subject)
        return self.git("rev-parse", "HEAD")

    def write(self, words: list[str], subject: str = "edit") -> str:
        """Save the document with these paragraphs and commit it."""
        self.path.write_bytes(MAKERS[self.path.suffix](*words))
        return self.commit(subject)

    def save(self, raw: bytes, subject: str = "save") -> str:
        """Commit these bytes as the document."""
        self.path.write_bytes(raw)
        return self.commit(subject)

    def ask(self, commit: str | None = None, **query: object) -> dict:
        """GET /api/revision-diff for the document; the answer of a request that succeeds."""
        code, body = self.refused(commit, **query)
        self.assertEqual(code, 200, body)
        return body

    def refused(self, commit: str | None = None, **query: object) -> tuple[int, dict]:
        """GET /api/revision-diff for the document: its status and body."""
        named = {"doc": "wd", **({} if commit is None else {"commit": commit}), **query}
        return self.call("GET", "/api/revision-diff?" + "&".join("%s=%s" % item for item in named.items()))

    def pin(self, lo: int, hi: int) -> int:
        """Pin paragraphs lo to hi of the document as it is on disk."""
        code, made = self.call(
            "POST", "/api/pin", {"doc": "wd", "file": str(self.path), "lo": lo, "hi": hi, "note": "fix"}
        )
        self.assertEqual(code, 200, made)
        return made["id"]

    def close(self, pin: int, commit: str, *changes: tuple[int, int]) -> None:
        """Close the pin with the commit as its ref and, when given, the paragraph ranges it changed."""
        ranges = [{"file": self.path.name, "lo": lo, "hi": hi} for lo, hi in changes]
        body = {"ref": commit[:10], "reply": "done", **({"changes": ranges} if ranges else {})}
        code, answer = self.call("POST", "/api/pins/%d/close" % pin, body)
        self.assertEqual(code, 200, answer)


class ParagraphDiff(ParagraphRepo):
    """What the diff of one commit says."""

    def test_an_edit_is_a_patch_of_paragraphs_in_every_format(self):
        """A reworded paragraph is one removed and one added line with three paragraphs around it, numbered as the pins
        number them, under git's own file header - for .docx, .hwp and .hwpx, and for a name of Hangul with a space."""
        for name in ("보고서 초안.docx", "보고서.hwp", "보고서.hwpx"):
            with self.subTest(name=name):
                self.serve(name)
                self.write(WORDS)
                commit = self.write(reworded(WORDS, p5="Beta is reworded."))
                self.assertEqual(
                    self.ask(commit),
                    {
                        "id": commit,
                        "diff": "diff --git a/{0} b/{0}\n--- a/{0}\n+++ b/{0}\n@@ -2,7 +2,7 @@\n \n Alpha is first.\n \n"
                        "-Beta is second.\n+Beta is reworded.\n Gamma.\n Delta.\n Epsilon.\n".format(name),
                        "truncated": False,
                    },
                )

    def test_paragraphs_put_in_and_taken_out_move_the_numbers_after_them(self):
        """Two paragraphs added after the second and one taken out near the end: the second hunk's new side starts one
        paragraph further than its old side."""
        words = [*WORDS[:2], "New one.", "New two.", *WORDS[2:7], *WORDS[8:]]
        diff = self.ask(self.write(words))["diff"]
        self.assertEqual(
            [line for line in diff.splitlines()[3:] if line[:1] in "@+-"],
            ["@@ -1,9 +1,10 @@", "+New one.", "+New two.", "-Epsilon."],
        )

    def test_a_paragraph_is_one_line_whatever_it_holds(self):
        """A line break inside a paragraph, a line separator and a form feed do not make two lines of it, so the numbers
        stay those of the pins."""
        odd = "Beta\u2028is\x0csecond\nagain."
        self.write(reworded(WORDS, p5=odd.replace("\x0c", " ")))
        diff = self.ask(self.write(reworded(WORDS, p5=odd.replace("\x0c", " "), p6="Gamma, reworded.")))["diff"]
        self.assertIn(
            "@@ -3,7 +3,7 @@\n Alpha is first.\n \n Beta is second again.\n-Gamma.\n+Gamma, reworded.\n", diff
        )

    def test_the_first_commit_and_a_deleted_document(self):
        """The root commit adds every paragraph, as git says it of a new file; a commit that deletes the document takes
        every paragraph out, and one that renames it to the served name adds them all, as for a text document."""
        diff = self.ask(self.first)["diff"]
        self.assertIn("new file mode 100644\n--- /dev/null\n+++ b/paper.docx\n@@ -0,0 +1,9 @@\n+Title\n+\n", diff)
        self.path.rename(self.src / "other.docx")
        gone = self.ask(self.commit("rename"))["diff"]
        self.assertIn("deleted file mode 100644\n--- a/paper.docx\n+++ /dev/null\n@@ -1,9 +0,0 @@\n-Title\n-\n", gone)
        (self.src / "other.docx").rename(self.path)
        self.assertIn("--- /dev/null\n+++ b/paper.docx\n", self.ask(self.commit("rename back"))["diff"])

    def test_only_the_history_of_the_document_is_read(self):
        """The list has the commits of the document's file alone, and another file's commit is refused."""
        self.main.write_text("Rewritten.\n", encoding="utf-8")
        other = self.commit("latex edit")
        edit = self.write(reworded(WORDS, p1="New title"), "word edit")
        code, body = self.call("GET", "/api/revisions?doc=wd")
        self.assertEqual((code, body["available"]), (200, True))
        self.assertEqual([row["id"] for row in body["revisions"]], [edit, self.first])
        code, body = self.refused(other)
        self.assertEqual((code, body["reason"]), (404, "commit_not_recent"))

    def test_a_merge_is_compared_with_its_first_parent(self):
        """The merge's diff has what came in from the branch and not what the main line already had."""
        self.git("checkout", "--quiet", "-b", "side")
        self.write(reworded(WORDS, p3="Alpha from the branch."))
        self.git("checkout", "--quiet", "main")
        self.write(reworded(WORDS, p9="Omega from main."))
        self.git("merge", "--quiet", "--no-commit", "-s", "ours", "side")
        merge = self.write(reworded(WORDS, p3="Alpha from the branch.", p9="Omega from main."))
        self.assertEqual(len(self.git("rev-list", "--parents", "-n", "1", merge).split()), 3)
        diff = self.ask(merge)["diff"]
        self.assertIn("-Alpha is first.\n+Alpha from the branch.\n", diff)
        self.assertNotIn("Omega", diff)

    def test_no_attribute_of_the_manuscript_makes_the_server_run_a_command(self):
        """A .gitattributes that names a textconv, an external diff and a filter for .docx files changes nothing: none of
        the three commands runs and the answer is the paragraphs'."""
        ran = self.src.parent / "ran"
        for setting in ("diff.word.textconv", "diff.word.command", "filter.word.clean", "filter.word.smudge"):
            self.git("config", setting, "sh -c 'touch \"%s\"; cat'" % ran)
        (self.src / ".gitattributes").write_text("*.docx diff=word\n", encoding="utf-8")
        commit = self.write(reworded(WORDS, p5="Beta is reworded."))
        (self.src / ".gitattributes").write_text("*.docx diff=word filter=word\n", encoding="utf-8")
        ran.unlink(missing_ok=True)
        self.assertIn("+Beta is reworded.\n", self.ask(commit)["diff"])
        self.assertIn("+Beta is reworded.\n", self.ask(commit, base=self.first)["diff"])
        self.assertFalse(ran.exists())

    def test_a_long_diff_is_cut(self):
        """The diff keeps the limit every source diff has, in whole characters wherever the limit falls in one, and says
        that it was cut."""
        for start in ("", "a", "aa"):
            with self.subTest(start=start):
                commit = self.write([start, *("긴 문단 %d번입니다." % number for number in range(12_000))])
                answer = self.ask(commit)
                self.assertTrue(answer["truncated"])
                self.assertLessEqual(len(answer["diff"].encode()), 256 * 1024)
                self.assertGreater(len(answer["diff"].encode()), 256 * 1024 - 4)
                self.assertNotIn("\ufffd", answer["diff"])
                self.write(WORDS)

    def test_a_document_of_many_empty_paragraphs_is_compared_quickly(self):
        """30,000 paragraphs, most of them empty, with 60 edits spread over them: the answer for a pin takes a second or
        two, most of it reading the two files. A comparison that pairs every empty paragraph with every other takes
        many minutes, so the bound is far from both."""
        words = [("Sentence %d." % number if number % 7 == 0 else "") for number in range(30_000)]
        self.write(words)
        pin = self.pin(1, 1)
        edited = [("Reworded %d." % at if at % 500 == 0 else text) for at, text in enumerate(words)]
        commit = self.write(edited)
        began = time.monotonic()
        scope = self.ask(commit, pin=pin)["scope"]
        self.assertLess(time.monotonic() - began, 60)
        self.assertEqual((scope["mode"], scope["hunks"], scope["other"]), ("pin", 1, 59))


class NothingToShow(ParagraphRepo):
    """Commits whose paragraphs are the same, or cannot be read."""

    name = "report.hwp"

    def test_a_commit_that_changed_no_paragraph_says_so(self):
        """format_only is true when the file changed and its paragraphs did not - in a commit, in a range, and for a pin,
        whose scope is then the whole commit. An edit of the words does not have the field."""
        self.serve("paper.docx")
        self.write(WORDS)
        pin = self.pin(3, 3)
        edit = self.write(reworded(WORDS, p3="Alpha is reworded."))
        same = self.save(office.docx(*reworded(WORDS, p3="Alpha is reworded."), extra={"word/theme.xml": "<a/>"}))
        self.assertEqual(self.ask(same), {"id": same, "diff": "", "truncated": False, "format_only": True})
        self.assertNotIn("format_only", self.ask(edit))
        ranged = self.ask(same, base=edit)
        self.assertEqual((ranged["diff"], ranged["format_only"]), ("", True))
        self.assertEqual(ranged["files"], [{"path": "paper.docx", "add": 0, "del": 0}])
        self.close(pin, same)
        answer = self.ask(pin=pin)
        self.assertEqual((answer["id"], answer["format_only"]), (same, True))
        self.assertEqual((answer["scope"]["mode"], answer["scope"]["source"]), ("commit", "none"))

    def test_a_side_that_cannot_be_read_says_which_and_why(self):
        """unread names the sides whose paragraphs could not be read, each with its reason, for the commit that saved such
        a file and the one that replaced it; a document that is unreadable on both sides names both."""
        old_word = office.ole({"WordDocument": b"\xec\xa5" + bytes(4096)})
        for name, raw, reason in (
            ("report.hwp", office.hwp(WORDS, flags=1 | 2), "document_password"),
            ("report.hwp", office.hwp(WORDS, flags=1 | 4), "document_distribution"),
            ("report.hwp", b"not a document", "document_damaged"),
            ("report.hwpx", hwpx(*WORDS)[:200], "document_damaged"),
            ("paper.docx", old_word, "document_password_or_old"),
        ):
            with self.subTest(name=name, reason=reason):
                self.serve(name)
                self.write(WORDS, "readable " + reason)
                spoiled = self.save(raw)
                again = self.save(raw + b"\0")
                healed = self.write(reworded(WORDS, p1="Healed"))
                self.assertEqual(
                    self.ask(spoiled),
                    {"id": spoiled, "diff": "", "truncated": False, "unread": {"new": {"reason": reason}}},
                )
                self.assertEqual(self.ask(again)["unread"], {"old": {"reason": reason}, "new": {"reason": reason}})
                self.assertEqual(self.ask(healed)["unread"], {"old": {"reason": reason}})
                ranged = self.ask(healed, base=spoiled)
                self.assertEqual(ranged["unread"], {"old": {"reason": reason}})
                self.assertEqual(ranged["files"], [{"path": name, "add": None, "del": None}])

    def test_a_side_that_is_too_large_or_not_a_file_or_not_here(self):
        """A file past the limit is not read and its size is told; a symlink is not followed; content that Git does not
        have - a partial clone never fetches it - is unreadable. The pin's scope is then the whole commit."""
        pin = self.pin(3, 3)
        edit = self.write(reworded(WORDS, p3="Alpha is reworded."))
        size = int(self.git("cat-file", "-s", "HEAD:report.hwp"))
        with mock.patch.object(paragraph_service, "FILE_LIMIT", size - 1):
            unread = self.ask(edit)["unread"]
        self.assertEqual(unread["new"], {"reason": "source_too_large", "bytes": size, "limit": size - 1})
        self.path.unlink()
        self.path.symlink_to("main.tex")
        linked = self.commit("link")
        self.assertEqual(self.ask(linked)["unread"], {"new": {"reason": "not_a_file"}})
        oid = self.git("rev-parse", edit + ":report.hwp")
        lost = self.src / ".git" / "objects" / oid[:2] / oid[2:]
        lost.unlink()
        answer = self.ask(edit, pin=pin)
        self.assertEqual(answer["unread"], {"new": {"reason": "source_unreadable"}})
        self.assertEqual((answer["scope"]["mode"], answer["scope"]["hunks"]), ("commit", 0))

    def test_a_change_of_the_file_mode_alone(self):
        """The same content with another mode is no change of format: the diff is git's two mode lines."""
        self.git("update-index", "--chmod=+x", "report.hwp")
        self.git("commit", "--quiet", "-m", "mode")
        os.chmod(self.path, 0o755)
        answer = self.ask(self.git("rev-parse", "HEAD"))
        self.assertEqual(
            answer["diff"], "diff --git a/report.hwp b/report.hwp\nold mode 100644\nnew mode 100755\n", answer
        )
        self.assertNotIn("format_only", answer)

    def test_a_document_outside_git_has_no_history(self):
        """Without a repository the list answers as a text document's does: not available, and no diff."""
        shutil.rmtree(self.src / ".git")
        code, body = self.call("GET", "/api/revisions?doc=wd")
        self.assertEqual((code, body["available"], body["revisions"]), (200, False, []))
        code, body = self.refused(self.first)
        self.assertEqual((code, body["reason"]), (404, "no_history"))


class ParagraphRanges(ParagraphRepo):
    """Two commits compared."""

    def test_a_range_compares_the_paragraphs_of_its_two_ends(self):
        """What an edit in between did and undid is not in it; files counts paragraphs, and commits are the document's."""
        self.write(reworded(WORDS, p3="Alpha is wrong."))
        self.write(reworded(WORDS, p5="Beta is reworded."))
        last = self.write([*reworded(WORDS, p5="Beta is reworded."), "One more."])
        answer = self.ask(last, base=self.first)
        self.assertEqual((answer["base"], answer["commits"], len(answer["commit_ids"])), (self.first, 3, 3))
        self.assertEqual(answer["files"], [{"path": "paper.docx", "add": 2, "del": 1}])
        self.assertNotIn("Alpha is wrong.", answer["diff"])
        self.assertIn("-Beta is second.\n+Beta is reworded.\n", answer["diff"])
        self.assertIn("+One more.\n", answer["diff"])

    def test_a_range_whose_ends_hold_the_same_document(self):
        """An edit that was taken back leaves nothing: no diff, no file, and it is not called a change of format."""
        self.write(reworded(WORDS, p3="Alpha is wrong."))
        back = self.write(WORDS)
        answer = self.ask(back, base=self.first)
        self.assertEqual((answer["diff"], answer["files"], answer["commits"]), ("", [], 2))
        self.assertNotIn("format_only", answer)

    def test_a_range_from_another_line_starts_at_the_merge_base(self):
        """A base on a side branch is compared from where the two lines parted, as for any document."""
        self.git("checkout", "--quiet", "-b", "side")
        side = self.write(reworded(WORDS, p3="Alpha from the branch."))
        self.git("checkout", "--quiet", "main")
        self.write(reworded(WORDS, p9="Omega from main."))
        self.git("merge", "--quiet", "--no-commit", "-s", "ours", "side")
        self.write(reworded(WORDS, p3="Alpha from the branch.", p9="Omega from main."))
        head = self.git("rev-parse", "HEAD^1")
        answer = self.ask(head, base=side)
        self.assertEqual((answer["base"], answer["merge_base"]), (self.first, self.first))
        self.assertNotIn("Alpha from the branch.", answer["diff"])
        self.assertIn("+Omega from main.\n", answer["diff"])


class ParagraphPins(ParagraphRepo):
    """What of a commit belongs to a pin."""

    def test_the_recorded_paragraphs_decide_what_belongs_to_the_pin(self):
        """A pin closed with its changes gets those paragraphs, wherever it stood itself, and the rest apart."""
        pin = self.pin(3, 3)
        commit = self.write(reworded(WORDS, p3="Alpha is reworded.", p9="Omega is reworded."))
        self.close(pin, commit, (9, 9))
        answer = self.ask(pin=pin)
        scope = answer["scope"]
        self.assertEqual(
            (answer["id"], scope["mode"], scope["source"], scope["hunks"], scope["other"]),
            (commit, "pin", "changes", 1, 1),
        )
        self.assertIn(
            "@@ -6,4 +6,4 @@\n Gamma.\n Delta.\n Epsilon.\n-Omega is last.\n+Omega is reworded.\n", scope["diff"]
        )
        self.assertNotIn("Alpha", scope["diff"])
        self.assertIn("+Alpha is reworded.\n", scope["other_diff"])
        self.assertIn("+Alpha is reworded.\n", answer["diff"])

    def test_a_pin_without_recorded_paragraphs_is_found_by_its_text(self):
        """The pin's own paragraph decides, though paragraphs were put in before it in the same commit."""
        pin = self.pin(9, 9)
        words = reworded(WORDS, p9="Omega is reworded.")
        commit = self.write([*words[:2], "New one.", "New two.", *words[2:]])
        scope = self.ask(commit, pin=pin)["scope"]
        self.assertEqual((scope["mode"], scope["source"], scope["hunks"], scope["other"]), ("pin", "inferred", 1, 1))
        self.assertIn("@@ -6,4 +8,4 @@\n", scope["diff"])
        self.assertIn("-Omega is last.\n+Omega is reworded.\n", scope["diff"])
        self.assertIn("+New one.\n+New two.\n", scope["other_diff"])

    def test_a_large_file_does_not_cost_the_pin_its_scope(self):
        """A document with pictures passes the byte limit other files have for scoping; its paragraphs are small, so its
        pins keep their own part."""
        picture = {"word/media/image1.png": os.urandom(9 * 1024 * 1024)}
        self.save(office.docx(*WORDS, extra=picture))
        pin = self.pin(3, 3)
        commit = self.save(office.docx(*reworded(WORDS, p3="Alpha again.", p9="Omega again."), extra=picture))
        scope = self.ask(commit, pin=pin)["scope"]
        self.assertEqual((scope["mode"], scope["hunks"], scope["other"]), ("pin", 1, 1))

    def test_there_is_no_comparison_pdf_and_no_source_pair(self):
        """The routes of the comparison PDF and of the drawn comparison answer as for a document without one, before any
        folder is made, though a build draws this document and the commit changed a LaTeX file beside it too."""
        self.main.write_text(self.main.read_text(encoding="utf-8") + "% more\n", encoding="utf-8")
        commit = self.write(reworded(WORDS, p3="Alpha is reworded."))
        for method, path, body in (
            ("POST", "/api/revision-build", {"commit": commit, "doc": "wd"}),
            ("GET", "/api/revision-build?doc=wd&commit=" + commit, None),
            ("GET", "/api/revision-pdf?doc=wd&commit=" + commit, None),
            ("GET", "/api/revision-source?doc=wd&commit=" + commit, None),
        ):
            with self.subTest(method=method, path=path):
                code, answer = self.call(method, path, body)
                self.assertEqual((code, answer.get("reason")), (404, "commit_not_recent"))
        self.assertFalse((Path(self.doc.dir) / "revisions").exists())
