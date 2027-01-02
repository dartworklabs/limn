"""Comparing two commits (issue #188, docs/adr/0014-two-commit-comparison.md): the optional `base` of the revision
routes, the paged history and its window, and the answers that must not move when `base` is absent.

One deterministic repository (fixed authors and dates, so every SHA is the same on every machine) holds a root commit,
an edit, a commit outside the manuscript, a rename, a side branch merged back with --no-ff and a commit after the
merge. RangeSnapshot drives every request the viewer made before 0.4.19 - each commit's source diff, a pin's scoped
diff, the comparison build's status, POST and PDF, and the refusals - and compares the answers with
tests/data/revision_snapshot.json, recorded from the code before `base` existed: without `base` the bytes stay. A
deliberate change re-records it: LIMN_RECORD_SNAPSHOT=1 uv run pytest -q src/limn/revisions/tests/test_ranges.py.

Run: uv run pytest -q src/limn/revisions/tests/test_ranges.py
"""

import contextlib
import json
import os
import shutil
import subprocess
import time
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

from limn.revisions import (
    comparison,
    execution as revision_execution,
    git_service,
    history_access_service,
    range_service,
    window_service,
)
from limn.revisions.refusal_values import DiffFailed, NoMergeBase

from helpers import extract_js_fn, ps, run_node
from helpers_access import REPO_OLD, AccessBase, join_revision_workers
from helpers_old_git import old_git

SNAPSHOT = Path(__file__).resolve().parents[4] / "tests" / "data" / "revision_snapshot.json"
SIDE = "ms/sec/method.tex"


class RangeRepo(AccessBase):
    """The fixed repository of this module and a server pointed at its manuscript folder ms/."""

    def setUp(self):
        """Create unsigned commits, independent of the contributor's signing settings, in order: root
        (main.tex + sec/method.tex), alpha (two places, a pin on one of them closed with
        the commit), notes (outside the manuscript), rename (sec/method.tex -> sec/methods.tex with one line
        changed), then a branch `feature` with beta, trunk's gamma, the --no-ff merge of feature, and after (filler
        line). self.sha names each commit."""
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git not available")
        self.repo = self.src.parent
        self.clock = 0
        self.sha: dict[str, str] = {}
        self.git("init", "--quiet", "--initial-branch=main")
        self.git("config", "commit.gpgsign", "false")
        self.main.write_text(REPO_OLD, encoding="utf-8")
        (self.src / "sec").mkdir()
        (self.repo / SIDE).write_text("Method one.\nMethod two.\nMethod three.\n", encoding="utf-8")
        self.commit("root", "draft", "Alice Kim")
        self.pin_alpha = self.add(lo=4, hi=4, note="alpha")
        self.edit("Alpha paragraph talks about apples.", "Alpha paragraph talks about apricots.")
        self.edit("Filler one.", "Filler one, longer.")
        self.commit("alpha", "alpha and filler", "Bob Park")
        self.call(
            "POST",
            "/api/pins/%d/close" % self.pin_alpha,
            {"ref": self.sha["alpha"][:8], "changes": [{"file": "main.tex", "lo": 4, "hi": 4}]},
        )
        (self.repo / "other").mkdir()
        (self.repo / "other" / "notes.txt").write_text("notes\n", encoding="utf-8")
        self.commit("notes", "notes outside the manuscript", "Alice Kim", paths=("other",))
        self.git("mv", SIDE, "ms/sec/methods.tex")
        (self.repo / "ms/sec/methods.tex").write_text("Method one.\nMethod 2.\nMethod three.\n", encoding="utf-8")
        self.commit("rename", "rename method to methods", "Alice Kim")
        self.git("checkout", "--quiet", "-b", "feature")
        self.edit("Beta paragraph talks about bananas.", "Beta paragraph talks about blueberries.")
        self.commit("beta", "beta on the branch", "Bob Park")
        self.git("checkout", "--quiet", "main")
        self.edit("Gamma paragraph talks about cherries.", "Gamma paragraph talks about cranberries.")
        self.commit("gamma", "gamma on trunk", "Alice Kim")
        self.tick()
        self.git("merge", "--quiet", "--no-ff", "-m", "merge feature", "feature")
        self.sha["merge"] = self.head()
        self.edit("Filler eight.", "Filler eight, reworded.")
        self.commit("after", "after the merge", "Bob Park")

    def env(self, who: str = "Alice Kim") -> dict[str, str]:
        """git's environment with this author and committer and the current fixed clock (2026-09-21 + ticks hours)."""
        when = "2026-09-21T%02d:00:00+09:00" % (8 + self.clock)
        email = who.split()[0].lower() + "@example.com"
        return dict(
            os.environ,
            GIT_AUTHOR_NAME=who,
            GIT_AUTHOR_EMAIL=email,
            GIT_COMMITTER_NAME=who,
            GIT_COMMITTER_EMAIL=email,
            GIT_AUTHOR_DATE=when,
            GIT_COMMITTER_DATE=when,
        )

    def git(self, *args: str, who: str = "Alice Kim") -> str:
        """Run git in the repository at the fixed clock; returns its stdout (a failure raises)."""
        return subprocess.run(
            ["git", *args], cwd=self.repo, check=True, capture_output=True, text=True, env=self.env(who)
        ).stdout

    def tick(self) -> None:
        """Move the fixed clock one hour on, so commits are ordered by time as written."""
        self.clock += 1

    def head(self) -> str:
        """The full SHA-1 of HEAD."""
        return self.git("rev-parse", "HEAD").strip()

    def edit(self, old: str, new: str) -> None:
        """Replace old by new in main.tex, with an mtime ahead so the server sees the file as changed."""
        self.main.write_text(self.main.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
        t = time.time() + 5
        os.utime(self.main, (t, t))

    def commit(self, name: str, msg: str, who: str, paths: tuple[str, ...] = ("ms",)) -> str:
        """Commit paths as who at the next tick; records and returns the SHA under name."""
        self.tick()
        self.git("add", *paths, who=who)
        self.git("commit", "--quiet", "-m", msg, who=who)
        self.sha[name] = self.head()
        return self.sha[name]

    def masked(self, data: object) -> object:
        """data as JSON with every known SHA written as <name> (short forms too) and job_id as <KEY>, so a snapshot
        reads as the fixture and does not depend on the temporary folder."""
        if isinstance(data, dict) and "job_id" in data:
            data = dict(data, job_id="<KEY>")
        text = json.dumps(data, ensure_ascii=False)
        for name, sha in self.sha.items():
            text = text.replace(sha, "<%s>" % name).replace(sha[:8], "<%s:8>" % name)
        return json.loads(text)

    def call(self, method, path, body=None, headers=None, peer="127.0.0.1", token=None):
        """AccessBase.call, keeping a PDF answer's text in self.last_body_text."""
        code, out = super().call(method, path, body, headers, peer, token)
        self.last_body_text = out if isinstance(out, str) else None
        return code, out

    def wait_build(self, query: str) -> dict:
        """GET /api/revision-build?<query> once the comparison's worker thread has ended (join_revision_workers)."""
        join_revision_workers(self)
        code, body = self.call("GET", "/api/revision-build?" + query)
        self.assertFalse(code == 200 and body.get("state") == "running", body)
        return body


def fake_compile(spec, jobdir, timeout):
    """A comparison build that writes a PDF naming its two sides, instead of latexdiff and latexmk."""
    (jobdir / "revision.pdf").write_bytes(b"%PDF-1.4\n" + spec.base.encode() + b".." + spec.head.encode())
    return comparison.ComparisonBuilt(["fake build"])


class RangeSnapshot(RangeRepo):
    """Every answer without `base` is the one recorded before `base` existed."""

    def test_answers_without_base_are_the_recorded_ones(self):
        """The source diff of every listed commit, the pin's scoped diff, the build status, POST and PDF of every
        commit with a parent, and the refusals - status and body - equal tests/data/revision_snapshot.json; the
        history's rows keep their id, date and subject (as a set). LIMN_RECORD_SNAPSHOT=1 re-records - from the code
        before `base` (03c5b0e), so the file stays the old answers."""
        seen = []

        def step(method: str, path: str, body: object | None = None) -> None:
            """Send one request and record its status and masked body under its masked request line."""
            code, out = self.call(method, path, body)
            seen.append({"step": "%s %s" % (method, self.masked(path)), "status": code, "body": self.masked(out)})

        code, history = self.call("GET", "/api/revisions")
        # The unpaged list keeps its rows (id, date, subject) but is in ancestry order since 0.4.19 (api.md §두 커밋
        # 사이): compared as a set here; RangeHistory and OneWindow pin its order.
        rows = sorted(
            ({k: r[k] for k in ("id", "date", "subject")} for r in history["revisions"]), key=lambda r: r["id"]
        )
        seen.append({"step": "GET /api/revisions", "status": code, "body": self.masked(dict(history, revisions=rows))})
        ids = [self.sha[n] for n in ("after", "merge", "gamma", "beta", "rename", "alpha", "root")]
        for commit in ids:
            step("GET", "/api/revision-diff?commit=" + commit)
        step("GET", "/api/revision-diff?commit=%s&pin=%d" % (self.sha["alpha"], self.pin_alpha))
        step("GET", "/api/revision-diff?commit=" + self.sha["notes"])
        step("GET", "/api/revision-diff?commit=HEAD")
        step("POST", "/api/revision-build", {"commit": self.sha["root"]})
        with mock.patch.object(revision_execution, "revision_compile", side_effect=fake_compile):
            for commit in ids[:-1]:
                step("GET", "/api/revision-build?commit=" + commit)
                step("GET", "/api/revision-pdf?commit=" + commit)
                code, out = self.call("POST", "/api/revision-build", {"commit": commit})
                seen.append(
                    {
                        "step": self.masked("POST build " + commit),
                        "status": code,
                        "body": self.masked({"base": out["base"]}),
                    }
                )
                seen.append(
                    {"step": self.masked("status " + commit), "body": self.masked(self.wait_build("commit=" + commit))}
                )
                code, _ = self.call("GET", "/api/revision-pdf?commit=" + commit)
                seen.append(
                    {"step": self.masked("pdf " + commit), "status": code, "body": self.masked(self.last_body_text)}
                )
            pin_query = "commit=%s&pin=%d" % (self.sha["alpha"], self.pin_alpha)
            code, out = self.call("POST", "/api/revision-build", {"commit": self.sha["alpha"], "pin": self.pin_alpha})
            kept = {k: out[k] for k in ("base", "head", "scope", "pin", "source", "hunks", "other")}
            seen.append({"step": "POST build <alpha> pin", "status": code, "body": self.masked(kept)})
            seen.append({"step": "status <alpha> pin", "body": self.masked(self.wait_build(pin_query))})
            step("GET", "/api/revision-pdf?" + pin_query)
        if os.environ.get("LIMN_RECORD_SNAPSHOT") == "1":
            SNAPSHOT.write_text(json.dumps(seen, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        recorded = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        self.assertEqual([s["step"] for s in seen], [s["step"] for s in recorded])
        for got, want in zip(seen, recorded, strict=True):
            self.assertEqual(got, want, got["step"])


class RangeHistory(RangeRepo):
    """GET /api/revisions: rows with author, time and parents, and paging over the document's history window."""

    def test_rows_carry_author_commit_time_and_parents(self):
        """Every row adds author, time (the commit time in ISO 8601) and parents (full SHA-1s, first parent first) to
        id, date and subject; a merge lists both parents, the root none."""
        code, body = self.call("GET", "/api/revisions")
        self.assertEqual(code, 200)
        rows = {r["id"]: r for r in body["revisions"]}
        after, merge, root = rows[self.sha["after"]], rows[self.sha["merge"]], rows[self.sha["root"]]
        self.assertEqual(list(after)[:3], ["id", "date", "subject"])
        self.assertEqual((after["author"], after["time"]), ("Bob Park", "2026-09-21T16:00:00+09:00"))
        self.assertEqual(after["parents"], [self.sha["merge"]])
        self.assertEqual(merge["parents"], [self.sha["gamma"], self.sha["beta"]])
        self.assertEqual(root["parents"], [])
        self.assertEqual(
            rows[self.sha["rename"]]["parents"], [self.sha["notes"]]
        )  # the true parent, not the listed one

    def test_a_commit_message_that_is_not_utf8_does_not_hide_the_history(self):
        """A commit object whose message holds bytes of another encoding without naming it (an importer wrote it) is a
        row like the others: its undecodable bytes read as U+FFFD, and the commits around it are listed."""
        message = "tree %s\nparent %s\nauthor A <a@example.com> 1790000000 +0900\ncommitter A <a@example.com> 1790000000 +0900\n\n"
        self.edit("Filler one", "Filler 1")
        self.git("add", "ms")
        raw = (message % (self.git("write-tree").strip(), self.head())).encode() + "본문 fix".encode("euc-kr") + b"\n"
        stored = subprocess.run(
            ["git", "hash-object", "-t", "commit", "-w", "--stdin"],
            cwd=self.repo,
            input=raw,
            check=True,
            capture_output=True,
        )
        self.git("reset", "--quiet", "--hard", stored.stdout.decode("ascii").strip())
        code, body = self.call("GET", "/api/revisions")
        self.assertEqual(code, 200, body)
        self.assertEqual([r["id"] for r in body["revisions"]][:2], [self.head(), self.sha["after"]])
        self.assertRegex(body["revisions"][0]["subject"], "^\ufffd+ fix$")

    def test_without_paging_the_answer_keeps_its_two_keys_and_twelve_rows(self):
        """No before or limit: {available, revisions} with the 12 most recent rows, as before paging existed."""
        for n in range(8):
            self.edit("\\end{document}", "%% more %d\n\\end{document}" % n)
            self.commit("more%d" % n, "more %d" % n, "Alice Kim")
        code, body = self.call("GET", "/api/revisions")
        self.assertEqual((code, sorted(body)), (200, ["available", "revisions"]))
        self.assertEqual(len(body["revisions"]), 12)

    def test_pages_follow_before_and_limit_and_say_whether_more_remain(self):
        """limit=n gives the n newest rows and more; before=<id> continues after that row; the last page has
        more: false. Pages list by ancestry: the merged branch's commit (beta) right below its merge, before trunk's
        gamma, and the unpaged list is the same order (one window, OneWindow)."""
        code, first = self.call("GET", "/api/revisions?limit=3")
        self.assertEqual(code, 200)
        ids = [r["id"] for r in first["revisions"]]
        self.assertEqual(ids, [self.sha["after"], self.sha["merge"], self.sha["beta"]])
        self.assertTrue(first["more"])
        code, second = self.call("GET", "/api/revisions?before=%s&limit=3" % ids[-1])
        self.assertEqual([r["id"] for r in second["revisions"]], [self.sha[n] for n in ("gamma", "rename", "alpha")])
        unpaged = [r["id"] for r in self.call("GET", "/api/revisions")[1]["revisions"]]
        self.assertEqual(unpaged[:3], [self.sha["after"], self.sha["merge"], self.sha["beta"]])
        self.assertTrue(second["more"])
        code, last = self.call("GET", "/api/revisions?before=%s&limit=3" % self.sha["alpha"])
        self.assertEqual(([r["id"] for r in last["revisions"]], last["more"]), ([self.sha["root"]], False))

    def test_paging_refusals(self):
        """A limit outside 1..50 or not a number is 400 bad_limit; a malformed before is 400 bad_commit; a before
        outside the document's history is 404 commit_not_recent."""
        for bad in ("0", "51", "x", "-1"):
            code, body = self.call("GET", "/api/revisions?limit=" + bad)
            self.assertEqual((code, body["reason"]), (400, "bad_limit"), bad)
        code, body = self.call("GET", "/api/revisions?before=HEAD")
        self.assertEqual((code, body["reason"]), (400, "bad_commit"))
        code, body = self.call("GET", "/api/revisions?before=" + self.sha["notes"])
        self.assertEqual((code, body["reason"]), (404, "commit_not_recent"))

    def test_the_window_reaches_past_the_twelve_newest(self):
        """A commit older than the 12 newest is still listed on a later page and can be diffed (the window is
        REVISION_HISTORY_MAX commits)."""
        for n in range(12):
            self.edit("\\end{document}", "%% more %d\n\\end{document}" % n)
            self.commit("more%d" % n, "more %d" % n, "Alice Kim")
        code, body = self.call("GET", "/api/revisions?before=%s&limit=50" % self.sha["more0"])
        self.assertIn(self.sha["alpha"], [r["id"] for r in body["revisions"]])
        code, body = self.call("GET", "/api/revision-diff?commit=" + self.sha["alpha"])
        self.assertEqual(code, 200, body)
        self.assertIn("+Alpha paragraph talks about apricots.", body["diff"])


class RangeSourceDiff(RangeRepo):
    """GET /api/revision-diff with base: the cumulative diff between two commits of the document's history."""

    def diff(self, base: str, commit: str):
        """GET /api/revision-diff?commit=<commit>&base=<base> -> (status, body)."""
        return self.call("GET", "/api/revision-diff?commit=%s&base=%s" % (self.sha[commit], self.sha[base]))

    def test_a_range_is_the_cumulative_diff_with_renames_paired(self):
        """base=alpha, commit=after: git diff -M alpha after over the manuscript, the rename as one file with its
        changed line, the count of manuscript commits in between and the changed files with their line counts."""
        code, body = self.diff("alpha", "after")
        self.assertEqual(code, 200, body)
        want = self.git("diff", "-M", "--unified=3", self.sha["alpha"], self.sha["after"], "--", "ms")
        self.assertEqual(body["diff"], want)
        self.assertIn("rename from ms/sec/method.tex", body["diff"])
        self.assertEqual((body["id"], body["base"], body["truncated"]), (self.sha["after"], self.sha["alpha"], False))
        self.assertNotIn("merge_base", body)
        self.assertEqual(body["commits"], 5)  # rename, beta, gamma, merge, after
        self.assertEqual(
            body["files"],
            [
                {"path": "ms/main.tex", "add": 3, "del": 3},
                {"path": "ms/sec/methods.tex", "old_path": "ms/sec/method.tex", "add": 1, "del": 1},
            ],
        )

    def test_a_file_with_a_hangul_name_is_named_in_the_diff(self):
        """The patch of a commit and of a range names a file outside ASCII as it is named, so the viewer can head the
        file's lines with it and find a pin's file among them."""
        (self.src / "본문.tex").write_text("Body one.\n", encoding="utf-8")
        before = self.commit("hangul", "add the body", "Alice Kim")
        (self.src / "본문.tex").write_text("Body two.\n", encoding="utf-8")
        after = self.commit("hangul edit", "edit the body", "Alice Kim")
        for query in ("commit=" + after, "commit=%s&base=%s" % (after, before)):
            code, body = self.call("GET", "/api/revision-diff?" + query)
            self.assertEqual(code, 200, body)
            self.assertIn("diff --git a/ms/본문.tex b/ms/본문.tex\n", body["diff"], query)

    def test_base_may_be_the_first_parent_of_a_listed_commit(self):
        """'From this commit' sends the commit's first parent as base, even when that parent is not itself in the
        manuscript history (notes only touched other/): the range then includes the commit."""
        code, body = self.diff("notes", "rename")
        self.assertEqual(code, 200, body)
        self.assertEqual((body["base"], body["commits"]), (self.sha["notes"], 1))
        self.assertIn("rename to ms/sec/methods.tex", body["diff"])

    def test_a_base_after_the_head_is_refused(self):
        """base newer than commit (a descendant of it) is 422 base_after_head: the server never swaps the ends."""
        code, body = self.diff("after", "alpha")
        self.assertEqual((code, body["reason"]), (422, "base_after_head"))
        self.assertIn("error", body)

    def test_a_side_branch_base_is_compared_from_the_merge_base(self):
        """beta (on the branch) is not an ancestor of gamma (on trunk): the old side is their merge base, and the
        answer names it in base and merge_base."""
        code, body = self.diff("beta", "gamma")
        self.assertEqual(code, 200, body)
        self.assertEqual((body["base"], body["merge_base"]), (self.sha["rename"], self.sha["rename"]))
        self.assertEqual(body["diff"], self.git("diff", "-M", self.sha["rename"], self.sha["gamma"], "--", "ms"))
        self.assertEqual(body["commits"], 1)

    def test_base_equal_to_commit_is_an_empty_range(self):
        """base == commit answers an empty diff with commits 0 and no files."""
        code, body = self.diff("gamma", "gamma")
        self.assertEqual(code, 200, body)
        self.assertEqual((body["diff"], body["commits"], body["commit_ids"], body["files"]), ("", 0, [], []))

    def test_a_base_outside_the_history_is_not_read(self):
        """A commit neither in the document's history nor a first parent of one is 404 commit_not_recent - however
        valid a Git object it is."""
        self.git("checkout", "--quiet", "-b", "elsewhere", self.sha["notes"])
        (self.repo / "other" / "notes.txt").write_text("elsewhere\n", encoding="utf-8")
        self.commit("elsewhere", "elsewhere", "Alice Kim", paths=("other",))
        self.git("checkout", "--quiet", "main")
        code, body = self.diff("elsewhere", "after")
        self.assertEqual((code, body["reason"]), (404, "commit_not_recent"))

    def test_malformed_base_and_base_with_pin_are_400(self):
        """A base that is not a full SHA-1 is 400 bad_commit; base and pin together are 400 pin_with_base on every
        revision route (phase 1 does not scope a range to a pin)."""
        code, body = self.call("GET", "/api/revision-diff?commit=%s&base=HEAD" % self.sha["after"])
        self.assertEqual((code, body["reason"]), (400, "bad_commit"))
        both = "commit=%s&base=%s&pin=%d" % (self.sha["after"], self.sha["alpha"], self.pin_alpha)
        for path in ("/api/revision-diff?", "/api/revision-build?", "/api/revision-pdf?"):
            code, body = self.call("GET", path + both)
            self.assertEqual((code, body["reason"]), (400, "pin_with_base"), path)
        code, body = self.call(
            "POST",
            "/api/revision-build",
            {"commit": self.sha["after"], "base": self.sha["alpha"], "pin": self.pin_alpha},
        )
        self.assertEqual((code, body["reason"]), (400, "pin_with_base"))

    def test_an_empty_base_is_the_single_commit_answer(self):
        """base= (empty) is absent: the single-commit answer, byte for byte."""
        plain = self.call("GET", "/api/revision-diff?commit=" + self.sha["after"])
        empty = self.call("GET", "/api/revision-diff?commit=%s&base=" % self.sha["after"])
        self.assertEqual(plain, empty)


class RangePdf(RangeRepo):
    """The comparison PDF of a range: POST/GET /api/revision-build and GET /api/revision-pdf with base."""

    def range_query(self, base: str, commit: str) -> str:
        """commit=<commit>&base=<base> for two named commits."""
        return "commit=%s&base=%s" % (self.sha[commit], self.sha[base])

    def build(self, base: str, commit: str) -> tuple[int, dict]:
        """POST /api/revision-build for the range base..commit with the fake build -> (status, body) of the POST."""
        return self.call("POST", "/api/revision-build", {"commit": self.sha[commit], "base": self.sha[base]})

    def cache_dir(self, body: dict) -> Path:
        """The cache folder of a status answer's job."""
        return ps.APP.C.state / "revisions" / body["job_id"]

    def test_a_range_build_compares_its_two_ends(self):
        """base=alpha, commit=after: the job's sides are alpha and after, its status says so, the PDF is served for
        the same query, and the cache folder is marked ranged."""
        with mock.patch.object(revision_execution, "revision_compile", side_effect=fake_compile):
            code, started = self.build("alpha", "after")
            self.assertEqual(code, 202, started)
            self.assertEqual((started["base"], started["head"]), (self.sha["alpha"], self.sha["after"]))
            status = self.wait_build(self.range_query("alpha", "after"))
        self.assertEqual(status["state"], "ready", status)
        self.assertNotIn("merge_base", status)
        code, _ = self.call("GET", "/api/revision-pdf?" + self.range_query("alpha", "after"))
        self.assertEqual(code, 200)
        self.assertEqual(self.last_body_text, "%PDF-1.4\n" + self.sha["alpha"] + ".." + self.sha["after"])
        self.assertTrue((self.cache_dir(status) / comparison.RANGED_MARK).is_file())

    def test_a_side_branch_range_builds_from_the_merge_base(self):
        """base=beta (on the branch), commit=gamma: the comparison starts at their merge base, named in base and in
        merge_base; merge_base is a field of the request, never stored in the shared status."""
        with mock.patch.object(revision_execution, "revision_compile", side_effect=fake_compile):
            code, started = self.build("beta", "gamma")
            self.assertEqual(code, 202, started)
            status = self.wait_build(self.range_query("beta", "gamma"))
        self.assertEqual((status["base"], status["merge_base"]), (self.sha["rename"], self.sha["rename"]))
        stored = json.loads((self.cache_dir(status) / "status.json").read_text(encoding="utf-8"))
        self.assertNotIn("merge_base", stored)

    def test_a_first_parent_base_shares_the_single_commit_comparison(self):
        """A range whose old side is the commit's first parent is the single commit's comparison: same key, found in
        the cache the single-commit request filled, not marked ranged."""
        with mock.patch.object(revision_execution, "revision_compile", side_effect=fake_compile):
            self.call("POST", "/api/revision-build", {"commit": self.sha["after"]})
            single = self.wait_build("commit=" + self.sha["after"])
        code, ranged = self.call("GET", "/api/revision-build?" + self.range_query("merge", "after"))
        self.assertEqual((code, ranged["state"], ranged["job_id"]), (200, "ready", single["job_id"]))
        self.assertFalse((self.cache_dir(single) / comparison.RANGED_MARK).exists())

    def test_the_range_refusals_of_the_build_routes(self):
        """base == commit is 422 empty_range (no comparison to build), base after commit 422 base_after_head, a base
        outside the history 404 commit_not_recent - on POST, the status and the PDF alike."""
        cases = [
            (self.range_query("gamma", "gamma"), 422, "empty_range"),
            (self.range_query("after", "alpha"), 422, "base_after_head"),
            ("commit=%s&base=%s" % (self.sha["after"], "0" * 40), 404, "commit_not_recent"),
        ]
        for query, status, reason in cases:
            commit, base = (part.split("=")[1] for part in query.split("&"))
            code, body = self.call("POST", "/api/revision-build", {"commit": commit, "base": base})
            self.assertEqual((code, body["reason"]), (status, reason), query)
            for path in ("/api/revision-build?", "/api/revision-pdf?"):
                code, body = self.call("GET", path + query)
                self.assertEqual((code, body["reason"]), (status, reason), path + query)

    def test_unrelated_histories_have_no_merge_base(self):
        """A commit from a history merged in with --allow-unrelated-histories shares no ancestor with a trunk commit
        from before that merge: 422 no_merge_base for the source diff and the comparison PDF."""
        self.git("checkout", "--quiet", "--orphan", "loose")
        self.git("rm", "-r", "--quiet", "--cached", ".")
        (self.src / "extra.tex").write_text("Loose text.\n", encoding="utf-8")
        self.commit("loose", "loose history", "Alice Kim", paths=("ms/extra.tex",))
        self.git("clean", "-fdq", "ms/sec")
        self.git("checkout", "--quiet", "-f", "main")
        self.tick()
        self.git("merge", "--quiet", "--allow-unrelated-histories", "-m", "join loose", "loose")
        query = self.range_query("loose", "after")
        code, body = self.call("GET", "/api/revision-diff?" + query)
        self.assertEqual((code, body.get("reason")), (422, "no_merge_base"), body)
        code, body = self.call("GET", "/api/revision-build?" + query)
        self.assertEqual((code, body.get("reason")), (422, "no_merge_base"), body)

    def test_ranged_comparisons_are_counted_apart_and_kept_at_most_four(self):
        """Ranged cache entries have their own limit (REVISION_RANGED_KEEP, 4): many ranges never push out
        single-commit or pin-scoped comparisons, and the oldest ranges go first."""
        from limn.revisions import jobs as revision_jobs

        root = revision_jobs.revision_cache_root(ps.APP.docs[0], create=True)
        whole = [root / ("%064x" % i) for i in range(3)]
        scoped = [root / ("%064x" % (50 + i)) for i in range(2)]
        ranged = [root / ("%064x" % (100 + i)) for i in range(comparison.REVISION_RANGED_KEEP + 3)]
        for i, d in enumerate(whole + scoped + ranged):
            d.mkdir()
            if d in scoped:
                (d / comparison.SCOPED_MARK).write_text("")
            if d in ranged:
                (d / comparison.RANGED_MARK).write_text("")
            t = time.time() - 1000 + (500 + i if d in ranged else i)  # every ranged entry is newer
            os.utime(d, (t, t))
        revision_jobs.revision_prune(root, "f" * 64, ps.APP.RT.revision_jobs.active)
        self.assertTrue(all(d.exists() for d in whole + scoped))
        self.assertEqual([d.exists() for d in ranged], [False] * 3 + [True] * comparison.REVISION_RANGED_KEEP)
        self.assertEqual(comparison.REVISION_RANGED_KEEP, 4)


class DatedRepo(AccessBase):
    """A manuscript repository whose commits carry fixed dates (author and committer), for histories whose date order
    and ancestry order disagree."""

    def git(self, when: str, *args: str) -> str:
        """Run git at the fixed time when (author and committer); its stdout."""
        env = dict(
            os.environ,
            GIT_AUTHOR_DATE=when,
            GIT_COMMITTER_DATE=when,
            GIT_AUTHOR_NAME="Alice Kim",
            GIT_COMMITTER_NAME="Alice Kim",
            GIT_AUTHOR_EMAIL="a@example.com",
            GIT_COMMITTER_EMAIL="a@example.com",
        )
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True, env=env).stdout

    def edit(self, line: int, text: str) -> None:
        """Replace line `line` of main.tex with text."""
        lines = self.main.read_text(encoding="utf-8").splitlines(keepends=True)
        lines[line - 1] = text + "\n"
        self.main.write_text("".join(lines), encoding="utf-8")

    def commit(self, name: str, when: str, subject: str | None = None) -> None:
        """Commit ms/ at when (subject: the message, name when None) and record the SHA under name."""
        self.git(when, "add", "ms")
        self.git(when, "commit", "--quiet", "-m", subject or name)
        self.sha[name] = self.git(when, "rev-parse", "HEAD").strip()

    def names(self, ids) -> list[str]:
        """The fixture names of ids, in order."""
        back = {v: k for k, v in self.sha.items()}
        return [back.get(i, i[:8]) for i in ids]


class OneWindow(DatedRepo):
    """One order and one set for every path that names commits (review of #188): the unpaged list, the paged list (the
    viewer's), the commits a pin's close_ref is resolved among, and the commits a request may name. The repository has
    a merged side line with dates older than everything on trunk, so date order and ancestry order disagree."""

    def setUp(self):
        """root; side line S1..S3 (dated in January) off root; trunk B1..B10 (September); the --no-ff merge of the
        side line; B11 and B12. A pin on the line S2 changes, closed with S2's hash and that line."""
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git not available")
        self.repo = self.src.parent
        self.sha: dict[str, str] = {}
        self.git("2026-09-01T08:00:00+09:00", "init", "--quiet", "--initial-branch=main")
        self.main.write_text("".join("Line %d.\n" % n for n in range(1, 41)), encoding="utf-8")
        self.commit("root", "2026-09-01T08:00:00+09:00")
        self.git("2026-09-01T08:00:00+09:00", "checkout", "--quiet", "-b", "side")
        for n in (1, 2, 3):
            self.edit(30 + n, "Side %d." % n)
            self.commit("S%d" % n, "2026-01-0%dT08:00:00+09:00" % n)
        self.git("2026-09-01T08:00:00+09:00", "checkout", "--quiet", "main")
        for n in range(1, 11):
            self.edit(n, "Trunk %d." % n)
            self.commit("B%d" % n, "2026-09-%02dT08:00:00+09:00" % (n + 1))
        self.git("2026-09-20T08:00:00+09:00", "merge", "--quiet", "--no-ff", "-m", "merge side", "side")
        self.sha["M"] = self.git("2026-09-20T08:00:00+09:00", "rev-parse", "HEAD").strip()
        for n in (11, 12):
            self.edit(n, "Trunk %d." % n)
            self.commit("B%d" % n, "2026-09-%02dT08:00:00+09:00" % (n + 10))
        self.pin = self.add(lo=32, hi=32, note="side two")
        self.call(
            "POST",
            "/api/pins/%d/close" % self.pin,
            {"ref": self.sha["S2"][:8], "changes": [{"file": "main.tex", "lo": 32, "hi": 32}]},
        )

    def test_the_lists_share_one_ancestry_order(self):
        """The unpaged answer is the first 12 rows of the paged one, in the same (ancestry) order: the merged line sits
        under its merge although its dates are older than all of trunk."""
        _, unpaged = self.call("GET", "/api/revisions")
        _, paged = self.call("GET", "/api/revisions?limit=50")
        ids = [r["id"] for r in paged["revisions"]]
        self.assertEqual([r["id"] for r in unpaged["revisions"]], ids[:12])
        self.assertEqual(self.names(ids[:6]), ["B12", "B11", "M", "S3", "S2", "S1"])

    def test_a_close_ref_on_the_side_line_is_resolved_among_the_listed_commits(self):
        """S2 is among the first 12 listed commits, so the pin's ref resolves to it and its recorded line is used."""
        code, body = self.call("GET", "/api/revision-diff?commit=%s&pin=%d" % (self.sha["S2"], self.pin))
        self.assertEqual(code, 200, body)
        self.assertEqual(body["scope"]["source"], "changes", body["scope"])

    def test_every_listed_commit_may_be_named(self):
        """With a window of 10, every commit the pages list is accepted and nothing else: the validation window and the
        list are one set."""
        with mock.patch.object(window_service, "REVISION_HISTORY_MAX", 10):
            listed, before = [], ""
            while True:
                _, page = self.call("GET", "/api/revisions?limit=4" + before)
                listed += [r["id"] for r in page["revisions"]]
                if not page["more"]:
                    break
                before = "&before=" + listed[-1]
            self.assertEqual(len(listed), 10)
            for commit in listed:
                code, body = self.call("GET", "/api/revision-diff?commit=" + commit)
                self.assertEqual(code, 200, (self.names([commit]), body))
            unlisted = [c for c in self.sha.values() if c not in listed]
            code, body = self.call("GET", "/api/revision-diff?commit=" + unlisted[0])
            self.assertEqual((code, body["reason"]), (404, "commit_not_recent"))

    def test_the_window_is_read_once_per_head(self):
        """Repeated requests at the same HEAD (a comparison's status poll) read the history once; a new commit reads it
        again."""
        calls = []
        real = window_service._log_rows

        def counted(*args, **kwargs):
            """_log_rows, recording each call."""
            calls.append(args)
            return real(*args, **kwargs)

        with mock.patch.object(window_service, "_log_rows", side_effect=counted):
            for _ in range(3):
                self.assertEqual(self.call("GET", "/api/revision-diff?commit=" + self.sha["B12"])[0], 200)
            self.assertEqual(len(calls), 1)
            self.edit(40, "Last.")
            self.commit("B13", "2026-09-30T08:00:00+09:00")
            self.assertEqual(self.call("GET", "/api/revision-diff?commit=" + self.sha["B13"])[0], 200)
            self.assertEqual(len(calls), 2)


class RangeBodyBase(RangeRepo):
    """POST /api/revision-build's body base is a full SHA-1 string when present (review of #188, api.md)."""

    def test_a_null_or_empty_body_base_is_refused(self):
        """A body base of null or "" is 400 bad_commit - not read as absent - so a body that names base always means
        a range; only the query's empty base= is absent, like pin=."""
        for base in (None, "", 5):
            code, body = self.call("POST", "/api/revision-build", {"commit": self.sha["after"], "base": base})
            self.assertEqual((code, body["reason"]), (400, "bad_commit"), base)


class RangeCommitIds(RangeRepo):
    """A range answer names the document's commits it covers, so the viewer paints what is compared (review of #188)."""

    def test_commit_ids_are_the_ranges_commits_in_ancestry_order(self):
        """commit_ids is `git rev-list --topo-order <old>..<commit>` over the manuscript - for a side-line base, from
        the merge base - and commits is its length; an empty range names none."""
        for base, commit in (("alpha", "after"), ("beta", "gamma"), ("notes", "rename"), ("gamma", "gamma")):
            code, body = self.call("GET", "/api/revision-diff?commit=%s&base=%s" % (self.sha[commit], self.sha[base]))
            self.assertEqual(code, 200, body)
            want = self.git("rev-list", "--topo-order", "%s..%s" % (body["base"], self.sha[commit]), "--", "ms").split()
            self.assertEqual(body["commit_ids"], want, (base, commit))
            self.assertEqual(body["commits"], len(want))


class OldSideMergedLate(DatedRepo):
    """Re-review of #188: a side line dated before all of trunk and merged after it fills the window's first 12 rows,
    so a pin closed on an older trunk commit names a commit beyond them."""

    def setUp(self):
        """root; side S1..S12 (January, each its own file); trunk B1..B12 (September, line n of main.tex; B3's subject
        names #5); a pin on line 5 closed with B5's hash and that line; then the --no-ff merge M of the side line."""
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git not available")
        self.repo = self.src.parent
        self.sha = {}
        self.git("2026-09-01T08:00:00+09:00", "init", "--quiet", "--initial-branch=main")
        self.main.write_text("".join("Line %d.\n" % n for n in range(1, 41)), encoding="utf-8")
        self.commit("root", "2026-09-01T08:00:00+09:00")
        self.git("2026-09-01T08:00:00+09:00", "checkout", "--quiet", "-b", "side")
        for n in range(1, 13):
            (self.src / ("s%d.tex" % n)).write_text("Side %d.\n" % n, encoding="utf-8")
            self.commit("S%d" % n, "2026-01-%02dT08:00:00+09:00" % n)
        self.git("2026-09-01T08:00:00+09:00", "checkout", "--quiet", "main")
        for n in range(1, 13):
            self.edit(n, "Trunk %d." % n)
            self.commit("B%d" % n, "2026-09-%02dT08:00:00+09:00" % (n + 1), "B3 (#5)" if n == 3 else None)
        self.pin = self.add(lo=5, hi=5, note="trunk five")
        self.call(
            "POST",
            "/api/pins/%d/close" % self.pin,
            {"ref": "fixed in %s" % self.sha["B5"][:8], "changes": [{"file": "main.tex", "lo": 5, "hi": 5}]},
        )
        self.git("2026-09-20T08:00:00+09:00", "merge", "--quiet", "--no-ff", "-m", "merge side", "side")
        self.sha["M"] = self.git("2026-09-20T08:00:00+09:00", "rev-parse", "HEAD").strip()

    def test_the_side_line_fills_the_first_rows(self):
        """The fixture is the repro: B5 is not among the window's first 12 rows."""
        _, unpaged = self.call("GET", "/api/revisions")
        self.assertNotIn(self.sha["B5"], [r["id"] for r in unpaged["revisions"]])

    def test_a_hash_close_ref_is_found_in_the_whole_window(self):
        """The pin's ref names B5 by hash: it is resolved in the whole window, so B5's view uses the recorded line."""
        code, body = self.call("GET", "/api/revision-diff?commit=%s&pin=%d" % (self.sha["B5"], self.pin))
        self.assertEqual(code, 200, body)
        self.assertEqual(body["scope"]["source"], "changes", body["scope"])

    def test_the_viewer_matches_a_hash_in_every_row_and_a_pr_number_in_the_first_12(self):
        """matchRevision, given the paged rows, finds B5 by hash beyond the first 12 rows - as the server does - and
        looks for a PR number only in the first 12 (a #N deeper in the history is not this pin's)."""
        if not shutil.which("node"):
            self.skipTest("node not available")
        _, paged = self.call("GET", "/api/revisions?limit=50")
        rows = paged["revisions"]
        js = extract_js_fn("matchRevision")
        refs = ["fixed in %s" % self.sha["B5"][:8], "#5"]
        out = run_node(
            js
            + "\nconsole.log(JSON.stringify(%s.map(r=>matchRevision(r,%s,12))));" % (json.dumps(refs), json.dumps(rows))
        )
        by_hash, by_pr = json.loads(out)
        self.assertEqual((by_hash["id"], by_hash["via"]), (self.sha["B5"], "sha"))
        self.assertIsNone(by_pr)


class BaseTooOld(RangeRepo):
    """A base that is this document's commit but older than the window is told apart from one the history does not
    have (re-review of #188): the viewer keeps such a last-seen record."""

    def test_an_older_document_commit_is_base_too_old(self):
        """With a window of 4, alpha (a manuscript commit, an ancestor of HEAD) is 404 base_too_old; a commit the
        document's history does not have stays 404 commit_not_recent, and so does notes (not a manuscript commit)."""
        with mock.patch.object(window_service, "REVISION_HISTORY_MAX", 4):
            query = "/api/revision-diff?commit=%s&base=" % self.sha["after"]
            code, body = self.call("GET", query + self.sha["alpha"])
            self.assertEqual((code, body["reason"]), (404, "base_too_old"), body)
            code, body = self.call(
                "GET", "/api/revision-build?commit=%s&base=%s" % (self.sha["after"], self.sha["alpha"])
            )
            self.assertEqual((code, body["reason"]), (404, "base_too_old"), body)
            for other in ("0" * 40, self.sha["notes"]):
                code, body = self.call("GET", query + other)
                self.assertEqual((code, body["reason"]), (404, "commit_not_recent"), other)

    def test_a_base_git_could_not_look_up_is_unreadable(self):
        """When git fails over whether alpha is an ancestor, or whether it changed the manuscript, no route says that
        the history does not have it - the viewer would drop its last-seen record. The next request asks again."""
        ends = "?commit=%s&base=%s" % (self.sha["after"], self.sha["alpha"])
        with mock.patch.object(window_service, "REVISION_HISTORY_MAX", 4):
            for words in (["merge-base", "--is-ancestor"], ["rev-list", "-1"]):

                def fails(args, *rest, words=words):
                    """git, which ends with an error at words."""
                    return (128, "", "fatal: no answer") if args[:2] == words else git_service.git(args, *rest)

                for path in ("/api/revision-diff", "/api/revision-build"):
                    with self.subTest(words=words, path=path):
                        with (
                            mock.patch.object(history_access_service, "git", fails),
                            mock.patch.object(range_service, "git", fails),
                        ):
                            code, body = self.call("GET", path + ends)
                        self.assertEqual((code, body["reason"]), (404, "diff_unreadable"), body)
                        code, body = self.call("GET", path + ends)
                        self.assertEqual((code, body["reason"]), (404, "base_too_old"), body)


class IsAncestor(unittest.TestCase):
    """What an end of `git merge-base --is-ancestor` says about a commit, with git in place of a repository: one git
    ends a read that failed with the status of a no, another with one of its own."""

    def ask(self, *ancestor, history=(0, "new\nold\n", "")):
        """(the answer, whether the history was read) when git ends the question with ancestor and the list of the
        history with history."""
        asked = []

        def git(args, *_rest):
            """git's two answers."""
            asked.append(args[0])
            return history if args[0] == "rev-list" else ancestor

        with mock.patch.object(history_access_service, "git", git):
            answer = history_access_service.is_ancestor(Path("repo"), "old", "new")
        return answer, "rev-list" in asked

    def test_a_yes_and_a_silent_no_are_taken_from_git(self):
        """Neither needs the history."""
        self.assertEqual(self.ask(0, "", ""), (True, False))
        self.assertEqual(self.ask(1, "", ""), (False, False))

    def test_any_other_end_is_decided_by_the_whole_history(self):
        """A commit that is missing from a history read to its end is not of it. One that is there, which git did not
        find, and a history that was not read to its end tell nothing."""
        for ended in ((1, "", "error: Could not read abc"), (128, "", "fatal: Not a valid commit name old")):
            for history, answer in (
                ((0, "new\nother\n", ""), False),
                ((0, "new\nold\n", ""), None),
                ((128, "new\n", "fatal: bad object"), None),
                ((None, "", ""), None),
            ):
                with self.subTest(ended=ended, history=history):
                    self.assertEqual(self.ask(*ended, history=history), (answer, True))

    def test_a_git_that_was_stopped_is_not_asked_for_more(self):
        """git out of time or killed has not answered, and the longer walk of the history is not tried after it."""
        self.assertEqual(self.ask(None, "", ""), (None, False))
        self.assertEqual(self.ask(-9, "", ""), (None, False))

    def test_a_no_with_an_error_does_not_part_two_ends_of_a_range(self):
        """Two ends have no commit in common only when git said so in silence, or both histories were read to their end
        and share none: an error at the question for an ancestor, or only at the one for the merge base, leaves it
        unknown, and so does a commit that both histories have."""
        error = "error: Could not read abc"
        for ancestor, base, walked, answer in (
            ("", "", (128, ""), NoMergeBase()),
            (error, error, (0, ""), NoMergeBase()),
            (error, error, (128, ""), DiffFailed()),
            ("", error, (128, ""), DiffFailed()),
            ("", error, (0, "c" * 40 + "\n"), DiffFailed()),
        ):

            def git(args, *_rest, ancestor=ancestor, base=base, walked=walked):
                """git, which says no to every question about the two ends."""
                if args[0] == "rev-list":
                    return *walked, ""
                return 1, "", ancestor if "--is-ancestor" in args else base

            with (
                self.subTest(ancestor=ancestor, base=base, walked=walked),
                mock.patch.object(history_access_service, "git", git),
                mock.patch.object(range_service, "git", git),
            ):
                self.assertEqual(range_service.resolve_range(Path("repo"), "a" * 40, "b" * 40), answer)


class RangeOldSide(RangeRepo):
    """The old side of a range between two lines is a commit nobody named, their merge base: it is read only when what
    it holds is of the document's own history."""

    def lines_from_a_fork(self, between: Callable[[], None], *kept: str) -> None:
        """Two topic branches (one, two) start at HEAD. Main then gets the commits between makes, the last being fork.
        Each topic edits main.tex, merges fork and takes only the files kept from it (the others stay the topic's), and
        edits main.tex again (left, right). Main merges both. The merge base of left and right is fork."""
        start = self.head()
        between()
        self.sha["fork"] = self.head()
        for name, line, end in (("one", "Filler two.", "left"), ("two", "Filler five.", "right")):
            self.git("checkout", "--quiet", "-B", name, start)
            self.edit(line, line + " Topic.")
            self.commit(name, "topic " + name, "Bob Park")
            self.tick()
            self.git("merge", "--quiet", "--no-ff", "--no-commit", "-s", "ours", self.sha["fork"])
            if kept:
                self.git("checkout", self.sha["fork"], "--", *kept)
            self.git("commit", "--quiet", "-m", "merge main into " + name)
            self.edit(line + " Topic.", line + " Topic, again.")
            self.commit(end, "after the merge in " + name, "Bob Park")
        self.git("checkout", "--quiet", "main")
        self.git("reset", "--quiet", "--hard", self.sha["left"])
        self.tick()
        self.git("merge", "--quiet", "--no-ff", "-m", "merge two", "two")
        self.assertEqual(self.git("merge-base", self.sha["left"], self.sha["right"]).strip(), self.sha["fork"])

    def edit_text(self, line: str = "Filler eight, reworded.") -> None:
        """Main replaces a line of main.tex."""
        self.edit(line, "SECRET-ON-MAIN")
        self.commit("dropped", "edit the text", "Alice Kim")

    def edit_table(self, cell: str = "SECRET-ON-MAIN") -> None:
        """Main edits ms/table.txt, a file of no suffix the history lists, which the manuscript may read."""
        (self.src / "table.txt").write_text(cell + "\n", encoding="utf-8")
        self.commit("table", "edit the table", "Alice Kim")

    def edit_outside(self) -> None:
        """Main edits a file outside the manuscript folder."""
        (self.repo / "other" / "notes.txt").write_text("more notes\n", encoding="utf-8")
        self.commit("outside", "more notes", "Alice Kim", paths=("other",))

    def changes_unreadable(self):
        """While this is entered, git answers no question about what each commit of a history changed."""
        real = git_service.read_git
        return mock.patch.object(
            history_access_service, "read_git", lambda args, *rest: None if "--raw" in args else real(args, *rest)
        )

    def listed(self) -> list[str]:
        """The ids of the history's rows."""
        return [row["id"] for row in self.call("GET", "/api/revisions?limit=50")[1]["revisions"]]

    def range(self, base: str = "left", commit: str = "right") -> str:
        """The query of the range between two named commits."""
        return "commit=%s&base=%s" % (self.sha[commit], self.sha[base])

    def pdf_is(self, status: int) -> None:
        """Every route of the comparison PDF answers the range left..right with status: 200 (202 when it starts), or
        404 commit_not_recent."""
        commit, base = self.sha["right"], self.sha["left"]
        with mock.patch.object(revision_execution, "revision_compile", side_effect=fake_compile):
            code, body = self.call("POST", "/api/revision-build", {"commit": commit, "base": base})
            join_revision_workers(self)
        self.assertIn(code, (200, 202) if status == 200 else (404,), body)
        for path in ("/api/revision-build?", "/api/revision-pdf?"):
            code, body = self.call("GET", path + self.range())
            self.assertEqual(code, status, body)
            if status == 404:
                self.assertEqual(body["reason"], "commit_not_recent")

    def test_a_range_never_starts_at_a_text_both_its_lines_dropped(self):
        """Both ends are listed, their merge base is not and neither is the edit it holds: every route refuses the range,
        in both directions, and prints nothing of it."""
        self.lines_from_a_fork(self.edit_text)
        listed = self.listed()
        self.assertTrue({self.sha["left"], self.sha["right"]}.issubset(listed))
        self.assertNotIn(self.sha["dropped"], listed)
        for query in (self.range(), self.range("right", "left")):
            code, body = self.call("GET", "/api/revision-diff?" + query)
            self.assertEqual((code, body.get("reason")), (404, "commit_not_recent"), body)
            self.assertNotIn("SECRET", json.dumps(body))
        self.pdf_is(404)

    def test_a_range_starts_at_an_unlisted_merge_base_whose_text_is_listed(self):
        """The merge base changed nothing of the manuscript and no listed commit is based on it: its text is that of a
        listed commit, so the range is compared from it as before, the PDF too."""
        self.lines_from_a_fork(self.edit_outside, "other")
        self.assertNotIn(self.sha["fork"], self.listed())
        code, body = self.call("GET", "/api/revision-diff?" + self.range())
        self.assertEqual((code, body.get("merge_base")), (200, self.sha["fork"]), body)
        self.pdf_is(200)

    def test_a_comparison_pdf_prints_no_file_both_its_lines_dropped(self):
        """Both lines dropped main's table, a file the history does not list, and kept main.tex: the source diff
        answers, the PDF - built from the whole folder of the merge base - does not."""
        self.edit_table("cell A")
        self.lines_from_a_fork(self.edit_table)
        code, body = self.call("GET", "/api/revision-diff?" + self.range())
        self.assertEqual((code, body.get("merge_base")), (200, self.sha["fork"]), body)
        self.assertNotIn("SECRET", json.dumps(body))
        self.pdf_is(404)

    def test_a_comparison_pdf_starts_at_a_table_both_its_lines_changed_since(self):
        """Nothing was dropped: main's table is the one both topics edited before they came to main.tex. No listed commit
        has that version of it in its folder, but the folder's own history does. A history git could not read is no
        missing commit."""
        rows = ["row %d\n" % n for n in range(9)]
        table = self.src / "table.txt"
        for first in ("draft\n", rows[0]):
            table.write_text("".join([first, *rows[1:]]), encoding="utf-8")
            self.commit("fork", "main's table", "Alice Kim")
        for name, line, end, row in (("one", "Filler two.", "left", 1), ("two", "Filler five.", "right", 7)):
            self.git("checkout", "--quiet", "-B", name, self.sha["fork"])
            table.write_text("".join([*rows[:row], name + "\n", *rows[row + 1 :]]), encoding="utf-8")
            self.commit("table", "the table of " + name, "Bob Park")
            self.edit(line, line + " Topic.")
            self.commit(end, "topic " + name, "Bob Park")
        self.git("checkout", "--quiet", "main")
        for name in ("one", "two"):
            self.git("merge", "--quiet", "--no-ff", "-m", "merge " + name, name)
        self.assertEqual(self.git("merge-base", self.sha["left"], self.sha["right"]).strip(), self.sha["fork"])
        self.assertEqual(self.call("GET", "/api/revision-diff?" + self.range())[0], 200)
        with self.changes_unreadable():
            code, body = self.call("GET", "/api/revision-build?" + self.range())
            self.assertEqual(body.get("reason"), "diff_unreadable", (code, body))
        self.pdf_is(200)

    def test_a_range_is_judged_alike_whatever_the_settings_of_git_log(self):
        """The fork took a file back as the first commit had it, and git is set to print logs in an encoding that is no
        superset of ASCII and to leave out what a first commit made: the text is still found in the history."""

        def take_back() -> None:
            """Main has the section of the first commit again, not the renamed one."""
            first = self.git("rev-list", "--max-parents=0", "HEAD").strip()
            self.git("rm", "--quiet", "ms/sec/methods.tex")
            self.git("checkout", first, "--", "ms/sec/method.tex")
            self.commit("dropped", "the first section again", "Alice Kim")

        self.lines_from_a_fork(take_back)
        self.git("config", "i18n.logOutputEncoding", "UTF-16")
        self.git("config", "log.showRoot", "false")
        self.assertNotIn(self.sha["dropped"], self.listed())
        self.assertEqual(self.call("GET", "/api/revision-diff?" + self.range())[0], 200)
        self.pdf_is(200)

    def test_a_range_asked_about_again_reads_no_history(self):
        """The state of a comparison is asked about every second: at one HEAD only the first answer reads the history,
        the PDF's folder check included."""
        self.lines_from_a_fork(self.edit_outside, "other")
        for path in ("/api/revision-diff?", "/api/revision-build?"):
            self.assertEqual(self.call("GET", path + self.range())[0], 200)
        with (
            mock.patch.object(history_access_service, "read_old_side_text", side_effect=AssertionError("read again")),
            mock.patch.object(
                history_access_service, "_read_folder_in_history", side_effect=AssertionError("read again")
            ),
        ):
            for path in ("/api/revision-diff?", "/api/revision-build?"):
                self.assertEqual(self.call("GET", path + self.range())[0], 200)

    def test_a_merge_base_older_than_the_window_is_still_compared(self):
        """Two long lines: their fork is listed, but not among the commits of the window. It is of the document's
        history all the same, and so is a fork whose text an older listed commit gave. What the listed one's folder held
        besides (a table both lines rewrote since) does not matter: it is a commit of the list, as those of the window. The
        list alone says so, whatever encoding git prints logs in: a history too large to read change by change is no
        reason to refuse it."""
        self.git("config", "i18n.logOutputEncoding", "UTF-16")
        for paths, aside in ((("ms",), "ms/table.txt"), (("other",), "other/aside.txt")):
            with self.subTest(paths=paths):
                if paths == ("ms",):
                    self.edit("Filler one, longer.", "Filler one, the fork.")
                    (self.src / "table.txt").write_text("the fork's\n", encoding="utf-8")
                else:
                    (self.repo / "other" / "notes.txt").write_text("fork\n", encoding="utf-8")
                fork = self.commit("fork", "the fork", "Alice Kim", paths=paths)
                ends = []
                for name, line in (("one", "Filler two."), ("two", "Filler five.")):
                    self.git("checkout", "--quiet", "-B", name, fork)
                    for n in range(3):
                        (self.repo / aside).write_text(str(n), encoding="utf-8")
                        self.commit("aside", "aside of " + name, "Bob Park", paths=(aside,))
                        self.main.write_text(self.main.read_text("utf-8").replace(line, line + "."), encoding="utf-8")
                        self.commit(name + str(n), name + str(n), "Bob Park")
                    ends.append(self.head())
                self.git("checkout", "--quiet", "main")
                self.git("reset", "--quiet", "--hard", ends[0])
                self.git("merge", "--quiet", "--no-ff", "-m", "merge two", "two")
                query = "commit=%s&base=%s" % (ends[1], ends[0])
                listed = self.changes_unreadable() if paths == ("ms",) else contextlib.nullcontext()
                with mock.patch.object(window_service, "REVISION_HISTORY_MAX", 7), listed:
                    code, body = self.call("GET", "/api/revision-diff?" + query)
                    self.assertEqual((code, body.get("merge_base")), (200, fork), body)
                    self.assertEqual(self.call("GET", "/api/revision-build?" + query)[0], 200)

    def test_a_history_git_could_not_read_gives_no_range_until_it_can(self):
        """A reading cut at its bound says nothing about the merge base: the range is not given, and the failure is not
        kept for the next request."""
        self.lines_from_a_fork(self.edit_outside, "other")
        for bound in ("READABLE_FILES_MAX", "FOLDER_FILES_MAX"):
            for route in ("revision-diff", "revision-build"):
                with self.subTest(bound=bound, route=route):
                    self.git("commit", "--quiet", "--allow-empty", "-m", "a new HEAD keeps no answer")
                    with mock.patch.object(history_access_service, bound, 1):
                        code, body = self.call("GET", "/api/%s?%s" % (route, self.range()))
                        self.assertEqual(body.get("reason"), "diff_unreadable", (code, body))
                    self.assertEqual(self.call("GET", "/api/%s?%s" % (route, self.range()))[0], 200)

    def test_a_folder_git_could_not_read_gives_no_pdf_until_it_can(self):
        """The merge base's text is known to be the history's when the listing of its folder fails: the PDF is not given
        as missing from the history, and is given once git answers."""
        self.lines_from_a_fork(self.edit_outside, "other")
        self.assertEqual(self.call("GET", "/api/revision-diff?" + self.range())[0], 200)
        for bound in ("READABLE_FILES_MAX", "FOLDER_FILES_MAX"):
            with self.subTest(bound), mock.patch.object(history_access_service, bound, 1):
                code, body = self.call("GET", "/api/revision-build?" + self.range())
                self.assertEqual(body.get("reason"), "diff_unreadable", (code, body))
        self.pdf_is(200)

    def test_a_range_starts_at_a_text_a_listed_commit_holds_too(self):
        """Main squashed a commit both branches stand on, or took an edit back: the history leaves main's commit out, but
        its text is that of a commit it lists, and the branches are compared, the PDF too."""

        def edit_and_take_back() -> None:
            """Main edits main.tex and takes the edit back."""
            self.edit("Filler eight, reworded.", "Filler eight, for a day.")
            self.commit("edit", "edit the text", "Alice Kim")
            self.edit("Filler eight, for a day.", "Filler eight, reworded.")
            self.commit("dropped", "take the edit back", "Alice Kim")

        self.lines_from_a_fork(edit_and_take_back)
        self.assertNotIn(self.sha["dropped"], self.listed())
        code, body = self.call("GET", "/api/revision-diff?" + self.range())
        self.assertEqual((code, body.get("merge_base")), (200, self.sha["dropped"]), body)
        self.pdf_is(200)

    def test_a_range_is_judged_alike_with_an_older_git(self):
        """git before 2.31 does not know the name of a diff of merges against each parent, by which the files of a merge
        base are looked for among those the history shows: the range is compared all the same."""
        self.lines_from_a_fork(self.edit_outside, "other")
        with old_git():
            code, body = self.call("GET", "/api/revision-diff?" + self.range())
        self.assertEqual((code, body.get("merge_base")), (200, self.sha["fork"]), body)

    def test_a_range_is_judged_at_the_head_its_window_was_read_at(self):
        """HEAD is on a branch that has the dropped text while the history is read, and back: the range is refused then
        and for as long as HEAD stays."""
        self.lines_from_a_fork(self.edit_text)
        self.listed()
        head, real = self.head(), git_service.read_git

        def moving(*args):
            """git, with HEAD on the fork."""
            self.git("update-ref", "HEAD", self.sha["fork"])
            try:
                return real(*args)
            finally:
                self.git("update-ref", "HEAD", head)

        with mock.patch.object(history_access_service, "read_git", moving):
            self.assertEqual(self.call("GET", "/api/revision-diff?" + self.range())[0], 404)
        self.assertEqual(self.call("GET", "/api/revision-diff?" + self.range())[0], 404)

    def test_two_ranges_of_one_history_are_judged_apart(self):
        """The answer about one merge base is not the answer about another: a range whose text the history has is asked
        first, then the one whose text both lines dropped."""
        self.lines_from_a_fork(self.edit_outside, "other")
        allowed = self.range()
        self.lines_from_a_fork(lambda: self.edit_text("Filler seven."))
        self.assertEqual(self.call("GET", "/api/revision-diff?" + allowed)[0], 200)
        code, body = self.call("GET", "/api/revision-diff?" + self.range())
        self.assertEqual((code, body.get("reason")), (404, "commit_not_recent"), body)
