"""The maintenance run computes a translation pair's lag list (spec §6 어디서 언제 계산하나, §11), on the real app and
real temporary repositories: before the pin lock, never under it and never in a GET. A commit is noticed by the
two-second check's stat of the repository's ref files - in a linked worktree too, and after refs are packed. What the
run draws under the lock follows the link read there; a computation that fails stops neither the pin pass nor the
places.

Run: uv run pytest -q tests/contracts/test_pair_maintenance.py
"""

import os
import shutil
import subprocess
import unittest
from unittest import mock

from limn.pins import maintenance
from limn.pins.pairing import git_queries, service as pair_service
from limn.platform import git as platform_git
from limn.security.access import LOCAL_ACTOR, READ_PATHS

from helpers import Base, add_pin, ps, req, split_resp
from helpers_pairs import serve_pair, write_links

SECTION = "\n## 번역 짝\n"
OFF = "번역 짝: 본문(`ms`) → English(`en`) · 연결 꺼짐 — 핀이 찍힌 문서만 고친다"
ENV = {
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "GIT_AUTHOR_DATE": "2026-12-11T09:30:12+09:00",
    "GIT_COMMITTER_DATE": "2026-12-11T09:30:12+09:00",
}


def git(cwd, *args):
    """Plain git in cwd with fixed names and dates; its output."""
    done = subprocess.run(["git", *args], cwd=cwd, env={**os.environ, **ENV}, check=True, capture_output=True)
    return done.stdout.decode("utf-8")


@unittest.skipUnless(shutil.which("git"), "git not available")
class PairMaintenanceTest(Base):
    """ms=en served from a repository at the manuscript root, both main files committed; computations are not held
    back (LAG_EVERY 0), so each pass that finds new inputs computes."""

    def setUp(self):
        """The pair in a new repository."""
        super().setUp()
        self.kr, self.en = serve_pair(self)
        git(self.src, "init", "-q", "-b", "main")
        self.commit("kr/main.tex", "en/main.tex", "main.tex")
        patcher = mock.patch.object(pair_service, "LAG_EVERY", 0.0)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.upkeep = ps.APP.assembly.pins.startup.maintain.__self__
        self.pairs = ps.APP.assembly.pins.commands.pairs

    def commit(self, *names, cwd=None):
        """Commit the named files below the manuscript root (in cwd, the root by default)."""
        where = cwd or self.src
        for name in names:
            git(where, "add", "--", name)
        git(where, "commit", "-qm", "edit")

    def edit_kr(self, old="ref 42.", new="ref 42, once more."):
        """Change kr/main.tex with a reliably newer timestamp."""
        stamp = self.kr.stat().st_mtime + 2
        self.kr.write_text(self.kr.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
        os.utime(self.kr, (stamp, stamp))

    def noticed(self):
        """Whether the watch's next two-second check would run a pass."""
        return any(maintenance.signature(path) != stamp for path, stamp in self.upkeep._observed.items())

    def lag(self):
        pair = self.pairs.pair_for("ms")
        assert pair is not None
        return self.pairs.lag(pair)

    def pins_md(self):
        return ps.APP.C.pins_md.read_text(encoding="utf-8")

    def get(self, path):
        status, _, body = split_resp(self.talk(req("GET", path)))
        return status, body

    def assert_commit_noticed_within_one_check(self, cwd):
        """With kr/main.tex edited and computed on, committing it moves only refs: the next check runs a pass, the list
        is pending until then and ready with the row after."""
        self.edit_kr()
        self.upkeep.run()
        self.upkeep.run()  # a file a pass reads for the first time is stamped by the pass after it
        self.assertEqual([r.why for r in self.lag().rows], ["changed"])
        self.assertFalse(self.noticed())
        self.commit("kr/main.tex", cwd=cwd)
        self.assertTrue(self.noticed())
        self.assertEqual(self.lag().state, "pending")
        self.upkeep.run()
        lag = self.lag()
        self.assertEqual((lag.state, [r.why for r in lag.rows]), ("ready", ["changed"]))
        self.assertFalse(self.noticed())

    def test_a_commit_is_noticed_within_one_check(self):
        self.assert_commit_noticed_within_one_check(self.src)

    def test_a_commit_in_a_linked_worktree_is_noticed(self):
        """The manuscript root is a linked worktree: .git is a file, HEAD lies in the main repository's worktrees
        folder and the branch file among its refs - two folders, both watched."""
        main = self.src.parent / "origin"
        shutil.copytree(self.src, main, ignore=shutil.ignore_patterns(".git"))
        git(main, "init", "-q", "-b", "main")
        self.commit("kr/main.tex", "en/main.tex", "main.tex", cwd=main)
        shutil.rmtree(self.src)
        git(main, "worktree", "add", "-q", "-b", "side", str(self.src))
        self.assertTrue((self.src / ".git").is_file())
        self.upkeep.run()
        watched = {p.resolve() for p in self.pairs.watched()}
        common = (main / ".git").resolve()
        self.assertIn(common / "refs" / "heads" / "side", watched)
        self.assertIn(common / "worktrees" / self.src.name / "HEAD", watched)
        self.assert_commit_noticed_within_one_check(self.src)

    def test_a_packed_ref_update_is_noticed(self):
        """Refs packed - the branch file gone into packed-refs - are noticed and stamped again with no computation;
        a commit after that writes the branch file anew and is noticed too."""
        self.upkeep.run()
        git(self.src, "pack-refs", "--all")
        self.assertTrue(self.noticed())
        calls = []
        real = git_queries.read_git
        with mock.patch.object(git_queries, "read_git", lambda *a: calls.append(a[0]) or real(*a)):
            self.upkeep.run()
        self.assertFalse(any("blame" in args for args in calls))
        self.assertEqual(self.lag().state, "ready")
        self.assertFalse(self.noticed())
        self.assert_commit_noticed_within_one_check(self.src)

    def test_the_run_after_an_edit_writes_pins_md_with_new_places(self):
        """A paragraph added above a pinned one moves its place; the next run draws the new place."""
        pid = add_pin(
            {"doc": "ms", "file": str(self.kr), "lo": 7, "hi": 7, "page": 1, "note": "n"}, dict(LOCAL_ACTOR)
        ).record["id"]
        self.upkeep.run()
        self.assertIn("- #%d · `en` · en/main.tex L7-L7 · 문단" % pid, self.pins_md())
        en = self.en.read_text(encoding="utf-8").replace("Gamma words", "One more line.\n\nGamma words")
        self.en.write_text(en, encoding="utf-8")
        self.assertTrue(self.noticed())
        self.upkeep.run()
        self.assertIn("- #%d · `en` · en/main.tex L9-L9 · 문단" % pid, self.pins_md())

    def test_a_pin_post_between_the_edit_and_the_run_writes_recomputing(self):
        """After an edit and before the next run, a pin POST draws the pair line pending; the run then draws today's
        places."""
        self.upkeep.run()
        self.edit_kr()
        pid = add_pin(
            {"doc": "ms", "file": str(self.kr), "lo": 7, "hi": 7, "page": 1, "note": "n"}, dict(LOCAL_ACTOR)
        ).record["id"]
        text = self.pins_md()
        self.assertIn("짝 자리: 다시 계산 중", text)
        self.assertNotIn(SECTION, text)
        self.upkeep.run()
        self.assertIn("- #%d · " % pid, self.pins_md())
        self.assertNotIn("다시 계산 중", self.pins_md())

    def test_the_link_switched_off_after_the_computation_and_before_the_lock_wins(self):
        """The run aligned and computed for a linked pair; the link is switched off before it takes the pin lock: the
        pins.md it writes says the link is off and has no place and no list."""
        add_pin({"doc": "ms", "file": str(self.kr), "lo": 3, "hi": 3, "page": 1, "note": "n"}, dict(LOCAL_ACTOR))
        self.edit_kr()

        def compute_then_switch_off():
            self.pairs.refresh()
            self.assertEqual(self.lag().state, "ready")
            write_links({"ms=en": {"linked": False}})

        with mock.patch.object(self.upkeep, "before_lock", compute_then_switch_off):
            self.upkeep.run()
        text = self.pins_md()
        self.assertIn(OFF, text)
        self.assertNotIn(SECTION, text)
        self.assertNotIn("원문이 앞선 문단", text)
        self.assertEqual(self.lag().state, "off")

    def test_a_failing_pair_computation_does_not_stop_pin_maintenance(self):
        """A lag computation that raises is reported; the places are drawn, pins.md is written and the list stays
        pending."""
        pid = add_pin(
            {"doc": "ms", "file": str(self.kr), "lo": 3, "hi": 3, "page": 1, "note": "n"}, dict(LOCAL_ACTOR)
        ).record["id"]
        ps.APP.C.pins_md.unlink()
        with mock.patch.object(pair_service, "rows_in", side_effect=RuntimeError("broken")):
            self.upkeep.run()
        self.assertIn("- #%d · " % pid, self.pins_md())
        self.assertEqual(self.lag().state, "pending")

    def test_no_get_runs_git(self):
        """With the list computed, every read path answers with no git run for the pair: the facts, the list and the
        places come from memory. The revision reads are git readers by design and are left out."""
        self.edit_kr()
        self.upkeep.run()
        self.assertEqual(self.lag().state, "ready")
        ran: list[object] = []

        def refused(args, *rest, **kwargs):
            ran.append(args)
            raise AssertionError("a GET ran git: %r" % (args,))

        paths = sorted(p for p in READ_PATHS if not p.startswith("/api/revision"))
        with mock.patch.object(platform_git, "run_git", refused):
            for path in paths:
                for query in ("", "?doc=ms", "?doc=en"):
                    with self.subTest(path=path + query):
                        self.get(path + query)
            status, body = self.get("/api/pair?doc=ms")
            self.assertEqual(status, 200, body)
            status, body = self.get("/api/pair-place?doc=ms&file=kr/main.tex&lo=3&hi=3")
            self.assertEqual(status, 200, body)
        self.assertEqual(ran, [])
        self.assertIn(b'"lag_state": "ready"', self.get("/api/pair?doc=en")[1])
