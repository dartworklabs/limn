"""Markdown history may name only the pictures referenced by each authorized Git side."""

import json
import shutil
from functools import partial
from pathlib import Path
from unittest import mock

from hypothesis import given, strategies as st

from limn.documents.assets import ASSET_MAX_BYTES, ASSET_POLICY
from limn.platform.files import in_state_folder
from limn.platform.git import run_git
from limn.revisions import git_service, window_service
from limn.revisions.image_parse import references
from limn.revisions.image_service import ImageReads
from limn.revisions.refusal_values import StepFailed
from limn.runtime.documents import Doc

from helpers import ps, req, split_resp
from helpers_access import AccessBase, talk_to, token_create, token_revoke
from helpers_folder_names import another_name
from helpers_old_git import old_git

A = b'<svg xmlns="http://www.w3.org/2000/svg"><title>A</title></svg>'
B = A.replace(b">A<", b">B<")
SOURCE = "# Notes\n\n![Temperature](../fig/chart.svg)\n"


class RevisionImages(AccessBase):
    """Use a nested document, a sibling image folder, and the actual guarded GET routes."""

    def setUp(self):
        """Commit a Markdown reference, then change only its target and finally an unrelated picture."""
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git unavailable")
        self.md = self.src / "notes/plan.md"
        self.pic = self.src / "fig/chart.svg"
        self.md.parent.mkdir()
        self.pic.parent.mkdir()
        self.md.write_text(SOURCE, encoding="utf-8")
        self.pic.write_bytes(A)
        paths = ps.APP.C.paths
        ps.APP.set_docs(
            [
                Doc("nt", "Notes", "markdown", self.md.parent, self.md, paths=paths),
                Doc("ms", "Main", "tex", self.src, self.main, paths=paths),
            ]
        )
        self.addCleanup(ps.APP.set_docs, None)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "alice@example.com")
        self.git("config", "user.name", "Alice")
        self.first = self.commit("initial")
        self.pic.write_bytes(B)
        self.swap = self.commit("chart only")
        self.other = self.src / "fig/other.svg"
        self.other.write_bytes(A)
        self.unrelated = self.commit("another document")

    def git(self, *args):
        """Run Git in the fixture and fail immediately on setup errors."""
        result = run_git(args, self.src, 10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def commit(self, subject):
        """Record all fixture changes and return the full SHA."""
        self.git("add", "-A")
        self.git("commit", "-qm", subject)
        return self.git("rev-parse", "HEAD")

    def commit_empty(self):
        """Move HEAD without a change of any file and return the full SHA."""
        self.git("commit", "-qm", "nothing changed", "--allow-empty")
        return self.git("rev-parse", "HEAD")

    def read(self, route, commit="", extra=""):
        """Request a JSON response with image history enabled."""
        return self.call("GET", f"/api/{route}?doc=nt&images=1&commit={commit}{extra}")

    def image(self, commit, side="new", ref=1, extra="", headers=None, doc="nt"):
        """Return raw image bytes or a refusal and check the policy even for early errors."""
        url = f"/api/revision-asset?doc={doc}&commit={commit}&side={side}&ref={ref}{extra}"
        code, hdrs, body = split_resp(talk_to(ps, req("GET", url, b"", headers)))
        self.assertEqual(hdrs["content-security-policy"], ASSET_POLICY)
        self.assertEqual(hdrs["cross-origin-resource-policy"], "same-origin")
        self.assertEqual(hdrs["x-content-type-options"], "nosniff")
        return code, hdrs, body

    def test_only_opted_in_markdown_lists_and_accepts_a_picture_change(self):
        """No unreferenced commit or image bytes enter the default history or text diff."""
        self.assertEqual([r["id"] for r in self.call("GET", "/api/revisions?doc=nt")[1]["revisions"]], [self.first])
        for route in ("revision-source", "revision-diff"):
            self.assertEqual(self.call("GET", f"/api/{route}?doc=nt&commit={self.swap}")[0], 404)
            self.assertEqual(self.read(route, self.unrelated)[0], 404)
        page = self.read("revisions", extra="&limit=1")[1]
        self.assertTrue(page["more"])
        self.assertEqual(page["revisions"][0]["id"], self.swap)
        self.assertTrue(page["revisions"][0]["images_only"])
        older = self.read("revisions", extra=f"&before={self.swap}")[1]["revisions"]
        self.assertEqual([row["id"] for row in older], [self.first])
        self.assertNotIn("images_only", older[0])
        self.assertEqual(self.read("revision-diff", self.swap)[1]["diff"], "")
        ranged = self.read("revision-diff", self.swap, "&base=" + self.first)[1]
        self.assertEqual((ranged["diff"], ranged["files"], ranged["commit_ids"]), ("", [], [self.swap]))
        self.assertEqual(self.image(self.unrelated)[0], 404)
        self.assertEqual(self.image(self.first, doc="ms")[0], 404)

    def test_the_picture_changes_do_not_depend_on_what_the_repository_makes_git_log_print(self):
        """A repository set to print signatures or another encoding lists the same picture changes as before."""
        _, before = self.read("revisions")
        self.assertIn(True, [row.get("images_only") for row in before["revisions"]])
        self.git("config", "log.showSignature", "true")
        self.git("config", "i18n.logOutputEncoding", "UTF-16")
        self.other.write_bytes(B)
        self.commit("another document again")  # the list is read again when HEAD moves
        _, after = self.read("revisions")
        self.assertEqual(after["revisions"], before["revisions"])

    def test_historical_bytes_survive_overwrite_deletion_and_cache_revalidation(self):
        """Recompute the selected ref in Git even when today's file has changed or vanished."""
        self.pic.write_bytes(b"<svg>current</svg>")
        source = self.read("revision-source", self.swap)[1]
        self.assertEqual(source["base"], self.first)
        for side, commit, content in (("old", self.first, A), ("new", self.swap, B)):
            oid = self.git("rev-parse", commit + ":fig/chart.svg")
            self.assertEqual(
                source[side]["images"], [{"line": 3, "ref": 1, "path": "fig/chart.svg", "oid": oid, "status": "ok"}]
            )
            code, headers, data = self.image(self.swap, side)
            self.assertEqual((code, data), (200, content))
            self.assertEqual(headers["content-type"], "image/svg+xml")
            self.assertEqual(headers["cache-control"], "private, no-cache")
            self.assertEqual(self.image(self.swap, side, headers={"If-None-Match": headers["etag"]})[0], 304)
        self.pic.unlink()
        removed = self.commit("remove chart")
        self.assertEqual(self.image(self.swap)[2], B)
        self.assertEqual(self.image(removed, "old")[2], B)
        self.assertEqual(self.image(removed)[0], 404)
        self.assertIsNone(self.read("revision-source", removed)[1]["new"]["images"][0]["oid"])
        self.assertIsNone(self.read("revision-source", self.first)[1]["old"])
        self.assertEqual(self.image(self.first, "old")[0], 404)
        self.assertEqual(self.image(self.first)[2], A)

    def test_ranges_follow_merge_base_and_reparse_the_reference_on_each_side(self):
        """A base on another line compares from the common ancestor, even for an image-only head."""
        self.git("checkout", "-qb", "branch", self.first)
        self.md.write_text(SOURCE.replace("chart", "branch"), encoding="utf-8")
        (self.other.parent / "branch.svg").write_bytes(B)
        branch = self.commit("other chart")
        self.git("checkout", "-q", "main")
        self.git("merge", "--no-ff", "-qm", "merge", "branch")
        base = "&base=" + branch
        source = self.read("revision-source", self.swap, base)[1]
        self.assertEqual((source["base"], source["merge_base"]), (self.first, self.first))
        self.assertEqual(self.image(self.swap, "old", extra=base)[2], A)
        self.assertEqual(self.image(branch, "new")[2], B)
        self.assertEqual(self.image(self.first, extra="&base=" + self.swap)[0], 422)
        self.assertEqual(self.image(self.swap, extra="&base=" + "f" * 40)[0], 404)

    def test_ref_is_never_a_client_supplied_object_or_path(self):
        """Only a positive ordinal selects a reference, and the access guard precedes 304."""
        for extra in ("&path=fig/other.svg", "&oid=" + self.swap, "&side=old", "&ref=2"):
            self.assertEqual(self.image(self.swap, extra=extra)[0], 400)
        for ref in ("0", "-1", "01", "abc", "9" * 80):
            self.assertEqual(self.image(self.swap, ref=ref)[0], 400)
        self.assertEqual(self.image(self.swap, side="both")[0], 400)
        self.assertEqual(self.image(self.swap, ref=2)[0], 404)
        _, token = token_create(ps.APP.C.state, "ci")
        auth = {"Authorization": "Bearer " + token}
        code, headers, _ = self.image(self.swap, headers=auth)
        self.assertEqual(code, 200)
        token_revoke(ps.APP.C.state, "ci")
        self.assertEqual(self.image(self.swap, headers={**auth, "If-None-Match": headers["etag"]})[0], 401)

    def test_only_unambiguous_references_authorize_reads_and_history(self):
        """Code, HTML, front matter, definitions and unsafe paths grant no access."""
        self.md.write_text(
            """---
![yaml](../fig/other.svg)
---

```md
![code](../fig/other.svg)
```

    ![code](../fig/other.svg)

<!--
![comment](../fig/other.svg)
-->

<div>
![html](../fig/other.svg)
</div>

`![code](../fig/other.svg)`
\\![escaped](../fig/other.svg)
![bad](../../outside.svg)
![hidden](../.secret/a.svg)
![remote](https://example.com/x.svg)
![reference][key]
[key]: ../fig/other.svg

![Allowed](../fig/chart.svg)
""",
            encoding="utf-8",
        )
        checked = self.commit("markup")
        self.other.write_bytes(B)
        unrelated = self.commit("only examples changed")
        self.assertEqual(
            [i["path"] for i in self.read("revision-source", checked)[1]["new"]["images"]], ["fig/chart.svg"]
        )
        self.assertEqual(self.image(checked)[2], B)
        self.assertEqual(self.image(unrelated)[0], 404)

    def test_refusals_for_links_lfs_format_size_and_pixels(self):
        """Historical pointers, links and non-images cannot be served as image bytes."""
        self.pic.unlink()
        self.pic.symlink_to("other.svg")
        (self.pic.parent / "large.svg").write_bytes(A + b" " * ASSET_MAX_BYTES)
        (self.pic.parent / "pointer.svg").write_bytes(b"version https://git-lfs.github.com/spec/v1\n")
        (self.pic.parent / "fake.svg").write_bytes(b"<html>not an image</html>")
        (self.pic.parent / "wide.png").write_bytes(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + (9000).to_bytes(4, "big") * 2)
        names = ("chart.svg", "large.svg", "pointer.svg", "fake.svg", "wide.png")
        self.md.write_text("".join(f"![x](../fig/{name})\n" for name in names), encoding="utf-8")
        commit = self.commit("unavailable")
        for ref, status in enumerate((404, 413, 415, 415, 413), 1):
            code, _, error = self.image(commit, ref=ref)
            self.assertEqual(code, status, error)
            self.assertTrue(json.loads(error)["reason"])

    def failing(self, number, ask=None):
        """What ask, a request (for the picture of the commit chart.svg changed in), is answered with the git read of this
        number failed (none for -1): its status and the reason of its refusal, and the reads that were asked for."""
        asked: list[str] = []
        git_exec = git_service.git_exec

        def read(args, *rest):
            """Git's own answer, but to the one read."""
            asked.append(" ".join(args[:2]))
            return StepFailed("timeout") if len(asked) - 1 == number else git_exec(args, *rest)

        with (
            mock.patch.object(git_service, "git_exec", side_effect=read),
            mock.patch.object(window_service, "git_exec", side_effect=read),
        ):
            code, *_, body = ask() if ask else self.image(self.swap)
        return (code, None if code == 200 else (body if isinstance(body, dict) else json.loads(body))["reason"]), asked

    def test_a_picture_git_could_not_read_is_not_called_missing(self):
        """Every read of git on the way to the picture's bytes, failed alone, refuses the request as unread, and the next
        request answers the bytes. Only a picture the version does not have is missing from it."""
        self.assertEqual(self.image(self.swap)[2], B)  # the history is read, and kept
        answer, reads = self.failing(-1)
        self.assertEqual(answer, (200, None))
        self.assertEqual(reads, ["ls-tree -z", "cat-file -s", "cat-file blob", "ls-tree -lz", "cat-file blob"])
        for number, command in enumerate(reads):
            with self.subTest(number=number, command=command):
                self.assertEqual(self.failing(number)[0], (404, "diff_unreadable"))
                self.assertEqual(self.failing(-1)[0], (200, None))
        self.md.write_text(SOURCE.replace("chart.svg", "absent.svg"), encoding="utf-8")
        code, _, body = self.image(self.commit("a picture that is not there"))
        self.assertEqual((code, json.loads(body)["reason"]), (404, "file_not_found"))

    def test_a_picture_change_git_could_not_read_is_not_called_unknown(self):
        """The same while the history is read for the first time: a commit that changed the picture alone, named by itself
        or as either end of a range, is not said to be outside the history, which lacks it only for that failure."""
        self.md.write_text(SOURCE + "\nMore.\n", encoding="utf-8")
        last = self.commit("text only")
        for extra, commit, side in (
            ("", self.swap, "new"),
            ("&base=" + self.first, self.swap, "new"),
            ("&base=" + self.swap, last, "old"),
        ):
            ask = partial(self.image, commit, side, extra=extra)
            self.commit_empty()
            answer, reads = self.failing(-1, ask)
            self.assertEqual((answer, "rev-list --topo-order" in reads), ((200, None), True), extra)
            for number, command in enumerate(reads):
                with self.subTest(extra=extra, number=number, command=command):
                    self.commit_empty()  # the history kept is of the HEAD before
                    self.assertEqual(self.failing(number, ask)[0], (404, "diff_unreadable"))
                    self.assertEqual(self.failing(-1, ask)[0], (200, None))

    def test_a_page_and_a_pin_s_reference_do_not_call_it_unknown_either(self):
        """The rows after such a commit, and the change a pin was closed with. What these can answer without the failed
        read they answer."""
        pin = self.call("POST", "/api/pin", {"doc": "nt", "file": str(self.md), "lo": 3, "hi": 3, "note": "chart"})[1][
            "id"
        ]
        self.assertEqual(self.call("POST", f"/api/pins/{pin}/close", {"reply": "ok", "ref": self.swap})[0], 200)
        for route, extra in (("revisions", "&before=" + self.swap), ("revision-diff", f"&pin={pin}")):
            ask = partial(self.call, "GET", f"/api/{route}?doc=nt&images=1{extra}")
            self.commit_empty()
            answer, reads = self.failing(-1, ask)
            self.assertEqual((answer, "rev-list --topo-order" in reads), ((200, None), True), route)
            answers = []
            for number in range(len(reads)):
                self.commit_empty()
                answers.append(self.failing(number, ask)[0])
            self.assertIn((404, "diff_unreadable"), answers, route)
            self.assertLessEqual(set(answers), {(200, None), (404, "diff_unreadable")}, route)

    def test_a_picture_whose_contents_are_not_here_is_not_called_missing(self):
        """A partial clone names a picture it has not fetched, and no request fetches it. The version has the picture, and
        the side says that it could not be read."""
        held = self.src / ".git/objects"
        whole = self.git("rev-parse", f"{self.swap}:fig/chart.svg")
        blob = held / whole[:2] / whole[2:]
        kept = blob.read_bytes()
        blob.unlink()
        code, _, body = self.image(self.swap)
        self.assertEqual((code, json.loads(body)["reason"]), (404, "diff_unreadable"))
        picture = self.read("revision-source", self.swap)[1]["new"]["images"][0]
        self.assertEqual((picture["status"], picture["oid"]), ("asset_unreadable", None))
        blob.write_bytes(kept)
        self.assertEqual(self.image(self.swap)[2], B)

    def test_each_commit_uses_its_own_document_even_after_the_link_moves(self):
        """The new reference neither grants past changes to that file nor keeps the old one visible."""
        self.md.write_text(SOURCE.replace("chart.svg", "other.svg"), encoding="utf-8")
        moved = self.commit("link edit")
        self.pic.write_bytes(A)
        ignored = self.commit("no longer referenced")
        self.other.write_bytes(B)
        latest = self.commit("now referenced")
        self.assertEqual(
            [row["id"] for row in self.read("revisions")[1]["revisions"]],
            [latest, moved, self.swap, self.first],
        )
        self.assertEqual(self.image(moved, "old")[2], B)
        self.assertEqual(self.image(moved)[2], A)
        self.assertEqual(self.image(ignored)[0], 404)
        self.assertEqual(self.image(self.unrelated)[0], 404)
        self.assertEqual(self.image(latest, "old", extra="&base=" + self.swap)[2], B)
        self.assertEqual(self.image(latest, "old", extra="&base=" + latest)[2], B)
        ranged = self.read("revision-diff", latest, "&base=" + self.first)[1]
        self.assertEqual(ranged["commit_ids"], [latest, moved, self.swap])
        self.assertEqual(ranged["commits"], 3)
        self.assertEqual([item["path"] for item in ranged["files"]], ["notes/plan.md"])

    def test_recent_scan_limit_never_removes_source_history_or_reuses_a_stale_head(self):
        """The 100th candidate still counts, while the 101st is outside the image window even after a cache hit."""
        for _ in range(98):
            self.git("commit", "-qm", "unrelated", "--allow-empty")
        self.assertEqual(self.image(self.swap)[2], B)
        self.git("commit", "-qm", "one more", "--allow-empty")
        self.assertEqual(self.failing(-1)[0], (404, "commit_not_recent"))
        self.assertEqual([row["id"] for row in self.read("revisions")[1]["revisions"]], [self.first])
        self.assertEqual(self.image(self.first)[2], A)

    def test_a_picture_change_is_listed_only_with_a_text_of_the_history(self):
        """A picture change shows the document's text of its commit too, so it is listed, and may be named, only where
        that text is of a commit of the text history. A change of the picture alone on a line whose text a merge left
        out is not listed; one on the line the merge kept is, also as the merge that brought it."""
        self.git("checkout", "-qb", "topic", self.first)
        self.md.write_text(SOURCE + "Kept.\n", encoding="utf-8")
        kept = self.commit("text of the topic")
        self.git("checkout", "-q", "main")
        self.md.write_text(SOURCE + "Left out.\n", encoding="utf-8")
        left_out = self.commit("text left out")
        self.pic.write_bytes(A)
        with_it = self.commit("picture beside the text left out")
        self.other.write_bytes(B)
        self.commit("nothing of the document")
        self.pic.write_bytes(B)
        again = self.commit("picture beside it again")
        self.git("merge", "-q", "--no-commit", "-s", "ours", "topic")
        self.git("checkout", "topic", "--", "notes/plan.md")
        self.commit("merge that keeps the text of the topic")
        self.git("checkout", "-qb", "chart")
        self.pic.write_bytes(A)
        chart = self.commit("chart of a branch")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "merge the chart", "chart")
        merged = self.git("rev-parse", "HEAD")
        listed = [row["id"] for row in self.read("revisions")[1]["revisions"]]
        self.assertEqual(listed, [merged, chart, kept, self.swap, self.first])
        for commit in (left_out, with_it, again):
            for route in ("revision-source", "revision-diff"):
                with self.subTest(route=route, commit=commit):
                    self.assertEqual(self.read(route, commit)[0], 404)
                    self.assertEqual(self.read(route, kept, "&base=" + commit)[0], 404)
            self.assertEqual(self.image(commit)[0], 404)
        self.assertEqual(self.read("revision-source", chart)[1]["new"]["lines"][-1], "Kept.")

    def test_merged_picture_branches_share_one_look_for_their_text(self):
        """Where a text comes from is asked of the whole history below a commit. Branches with the same text ask it once
        together, not once each: the time limit of a request is for every picture. So it is for branches that start
        before the last one was merged, and for branches of more than one commit."""
        start = self.first
        for n in range(4):
            self.git("checkout", "-qb", "chart%d" % n, start)
            for picture in (A, B, A):
                self.pic.write_bytes(picture + b"<!-- %d -->" % n)
                self.commit("chart %d" % n)
            self.git("checkout", "-q", "main")
            start = self.git("rev-parse", "HEAD")
            self.git("merge", "-q", "--no-ff", "-X", "theirs", "-m", "merge %d" % n, "chart%d" % n)
        with mock.patch.object(ImageReads, "_text_of", autospec=True, side_effect=ImageReads._text_of) as asked:
            body = self.read("revisions", extra="&limit=50")[1]
        pictures = [row["subject"] for row in body["revisions"] if row.get("images_only")]
        expected = ["chart %d" % n for n in range(4)] * 3 + ["merge %d" % n for n in range(4)] + ["chart only"]
        self.assertEqual(sorted(pictures), sorted(expected))
        self.assertNotIn("images_limited", body)
        self.assertEqual(asked.call_count, 1)

    def test_an_older_git_lists_the_same_picture_changes(self):
        """git before 2.31 cannot be asked for the changes against a merge's first parent alone by their name. A merge of
        a branch with a new picture is a row there too, and one that kept main's picture is none."""
        for name, picture, how in (("taken", B, "theirs"), ("kept", A, "ours")):
            self.git("checkout", "-qb", name)
            self.pic.write_bytes(picture + name.encode())
            self.commit("picture on " + name)
            self.git("checkout", "-q", "main")
            self.pic.write_bytes(A + b"main " + name.encode())
            self.commit("picture on main before " + name)
            self.git("merge", "-q", "--no-ff", "-X", how, "-m", "merge " + name, name)
        head = self.git("rev-parse", "HEAD")
        listed = self.read("revisions", extra="&limit=50")[1]
        self.assertIn("merge taken", [row["subject"] for row in listed["revisions"] if row.get("images_only")])
        self.assertNotIn("merge kept", [row["subject"] for row in listed["revisions"]])
        self.git("commit", "-q", "--amend", "-m", "merge kept, said anew")  # the list is read again when HEAD moves
        self.assertNotEqual(self.git("rev-parse", "HEAD"), head)
        with old_git():
            self.assertEqual(self.read("revisions", extra="&limit=50")[1], listed)

    def test_a_message_past_every_bound_takes_no_picture_change_away(self):
        """Which commits changed a picture is read without a word of theirs. A message longer than all that is read of
        them - of a commit listed, or of one that has nothing to do with the document - leaves the list as it is, and
        the row of the one listed has its subject cut as any other."""
        message = self.src.parent / "message"
        message.write_text("\u200b" * 1_500_000, encoding="utf-8")
        ids = [row["id"] for row in self.read("revisions")[1]["revisions"]]
        for picture in (self.pic, self.other):
            picture.write_bytes(A if picture == self.pic else B)
            self.git("commit", "-qa", "-F", str(message))
        body = self.read("revisions")[1]
        self.assertEqual([row["id"] for row in body["revisions"]], [self.git("rev-parse", "HEAD^"), *ids])
        self.assertEqual((body["revisions"][0]["subject"], "images_limited" in body), ("\u200b" * 180, False))

    def test_distinct_path_limit_keeps_repeated_occurrences_and_reports_truncation(self):
        """At most 64 unique paths qualify even when some are absent, and duplicates still have distinct ordinals."""
        many = "".join(f"![plot](../fig/{n}.svg)\n" for n in range(64))
        self.md.write_text(SOURCE + many + SOURCE, encoding="utf-8")
        commit = self.commit("many pictures")
        side = self.read("revision-source", commit)[1]["new"]
        self.assertTrue(side["images_limited"])
        self.assertEqual(len({r["path"] for r in side["images"]}), 64)
        self.assertEqual(side["images"][-1]["ref"], 65)
        self.assertEqual(self.image(commit, ref=65)[2], B)
        (self.pic.parent / "63.svg").write_bytes(B)
        excluded = self.commit("above the limit")
        history = self.read("revisions")[1]
        self.assertTrue(history["images_limited"])
        self.assertNotIn(excluded, [r["id"] for r in history["revisions"]])

    def test_only_the_selected_side_can_authorize_a_ref(self):
        """An ordinal valid in one revision cannot reach the other side or a different document."""
        self.md.write_text(SOURCE + "![extra](../fig/other.svg)\n", encoding="utf-8")
        more = self.commit("second image")
        self.assertEqual(self.image(more, "new", 2)[2], A)
        self.assertEqual(self.image(more, "old", 2)[0], 404)
        self.assertEqual(self.image(more, doc="unknown")[0], 404)
        self.assertEqual(self.image(more, headers={"Origin": "https://elsewhere.example.com"})[0], 403)


@given(st.lists(st.sampled_from(["..", ".", "state", ".hidden", "", "folder", "한글", "fig", "sub"]), max_size=12))
def test_resolved_references_always_stay_in_both_trees(parts):
    """Any accepted path is normalized inside the same nested repository and outside the state directory."""
    tree = Path("/manuscript")
    repo = tree / "sub"
    state = repo / "state"
    raw = "/".join([*parts, "plot.png"])
    refs = references(f"![a]({raw})", repo / "notes/plan.md", tree, in_state_folder(tree, state), repo)
    for item in refs.items:
        assert tree / item.path == repo / item.git_path
        assert not (tree / item.path).is_relative_to(state)
        assert not any(part.startswith(".") for part in item.path.split("/"))
        assert not Path(item.path).is_absolute()


def test_a_reference_into_the_state_folder_is_none_under_either_name(tmp_path):
    """A picture committed from the state folder is not shown, however the reference or the run names the folder."""
    tree = tmp_path.resolve()
    state = tree / "limn-state"
    state.mkdir()
    main = tree / "plan.md"
    with another_name(state, "Limn-State") as other:
        for held in (state, other):
            for name in ("limn-state", "Limn-State"):
                refs = references(f"![a]({name}/page.png)", main, tree, in_state_folder(tree, held), tree)
                assert refs.items == [], (held, name)
    refs = references("![a](fig/page.png)", main, tree, in_state_folder(tree, state), tree)
    assert [item.path for item in refs.items] == ["fig/page.png"]


def _pictures(text: str, main: str = "/tree/plan.md") -> tuple[list[tuple[int, str]], bool]:
    """The line and the path of each picture text shows as a document of the folder /tree, and whether some were cut."""
    tree = Path("/tree")
    found = references(text, Path(main), tree, in_state_folder(tree, tree / "state"), tree)
    return [(item.line, item.path) for item in found.items], found.limited


def test_pictures_around_a_displayed_formula_are_shown_and_none_inside_it():
    """A formula of one line ends on it, and one of several lines at the next pair of dollar signs."""
    text = "$$x$$\n\n![a](a.png)\n\n$$\n\n![b](b.png)\n\n$$\n\n![c](c.png)\n"
    assert _pictures(text) == ([(3, "a.png"), (11, "c.png")], False)


def test_a_document_outside_the_manuscript_shows_no_picture():
    """Its pictures would be read from outside the registered folder."""
    assert _pictures("![a](a.png)\n", "/elsewhere/plan.md") == ([], False)


def test_pictures_past_either_limit_are_left_out_and_said_to_be():
    """64 different files, any number of times up to 1,024 in all."""
    many = "".join("![a](p%d.png)\n\n" % at for at in range(65)) + "![a](p0.png)\n"
    shown, limited = _pictures(many)
    assert limited and [path for _line, path in shown] == ["p%d.png" % at for at in range(64)] + ["p0.png"]
    shown, limited = _pictures("![a](a.png)" * 1025 + "\n")
    assert limited and len(shown) == 1024
    assert not _pictures("![a](a.png)" * 1024 + "\n")[1]
