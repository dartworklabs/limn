"""limn.sync.rules - the pure rules of --git-pull and the remote-main watch, driven with plain values.

The pull against real repositories is src/limn/sync/tests/test_gitsync.py, and so is the server wiring (GET /api/meta's sync, a
build's pull) at its end. This file pins each rule, the outcome records of the agent contract, and the import boundary.

Run: uv run pytest -q src/limn/sync/tests/test_pull.py
"""

import ast
import typing
import unittest
from pathlib import Path

from limn.sync import rules as pull
from limn.sync.rules import (
    Building,
    Built,
    Pulled,
    PullFailed,
    PullSkipped,
    UpToDate,
    after_pull,
    behind,
    concerns_builds,
    deferred,
    fetch_failure,
    head_of,
    is_dirty,
    merged,
    needs_figure_build,
    needs_rebuild,
    pull_record,
    repo_top,
    settled,
    sync_state,
    tracks_main,
    unexpected,
)

A, B = "a" * 40, "b" * 40


class ModuleBoundary(unittest.TestCase):
    """limn.sync.rules decides; it runs nothing."""

    def test_imports_nothing_effectful(self):
        """Only typing, dataclasses and collections.abc: no subprocess, file, clock, thread or HTTP import, no limn."""
        tree = ast.parse(Path(pull.__file__).read_text(encoding="utf-8"))
        modules = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        modules |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertLessEqual(modules, {"__future__", "collections.abc", "dataclasses", "typing"})

    def test_refusal_set_names_the_two_refusals(self):
        """PullRefusal is the skipped and the failed pull; PullOutcome adds the two successes."""
        self.assertEqual(set(typing.get_args(pull.PullRefusal)), {PullSkipped, PullFailed})
        self.assertEqual(set(typing.get_args(pull.PullOutcome)), {Pulled, UpToDate, PullSkipped, PullFailed})


class PullRecords(unittest.TestCase):
    """pull_record(): the {"state", "reason", "head_before", "head_after"} object of the agent contract."""

    def test_each_outcome_writes_its_state_reason_and_heads_in_contract_order(self):
        """ok/up_to_date carry no reason; a refusal keeps HEAD on both sides; keys in the old order."""
        cases = [
            (Pulled(A, B), {"state": "ok", "reason": None, "head_before": A, "head_after": B}),
            (Pulled(None, B), {"state": "ok", "reason": None, "head_before": None, "head_after": B}),
            (UpToDate(A), {"state": "up_to_date", "reason": None, "head_before": A, "head_after": A}),
            (
                PullSkipped("not_git", None),
                {"state": "skipped", "reason": "not_git", "head_before": None, "head_after": None},
            ),
            (PullSkipped("dirty", A), {"state": "skipped", "reason": "dirty", "head_before": A, "head_after": A}),
            (
                PullFailed("fetch_timeout", A),
                {"state": "error", "reason": "fetch_timeout", "head_before": A, "head_after": A},
            ),
        ]
        for outcome, record in cases:
            with self.subTest(outcome=outcome):
                got = pull_record(outcome)
                self.assertEqual(got, record)
                self.assertEqual(list(got), ["state", "reason", "head_before", "head_after"])


class ReadingGit(unittest.TestCase):
    """What each git answer means for the pull."""

    def test_repo_top_needs_success_and_a_path(self):
        """The root as git names it on success, a space at its end included; None when git refused, could not run, or
        printed nothing."""
        self.assertEqual(repo_top(0, "/r/repo\n"), "/r/repo")
        self.assertEqual(repo_top(0, "/r/repo \n"), "/r/repo ")
        self.assertIsNone(repo_top(128, "fatal"))
        self.assertIsNone(repo_top(None, ""))
        self.assertIsNone(repo_top(0, "  \n"))

    def test_head_of_is_none_unless_git_succeeded(self):
        """rev-parse HEAD on an empty repository (or a git that could not run) gives no head."""
        self.assertEqual(head_of(0, A + "\n"), A)
        self.assertIsNone(head_of(0, "\n"))
        self.assertIsNone(head_of(128, ""))
        self.assertIsNone(head_of(128, "HEAD\n"))  # what git prints beside its error in a repository with no commit
        self.assertIsNone(head_of(None, ""))

    def test_fetch_failure_tells_timeout_from_error(self):
        """rc None (timeout or no git) is fetch_timeout, any other failure fetch_failed; success is no failure."""
        self.assertIsNone(fetch_failure(0, A))
        self.assertEqual(fetch_failure(None, A), PullFailed("fetch_timeout", A))
        self.assertEqual(fetch_failure(1, None), PullFailed("fetch_failed", None))

    def test_tracks_main_needs_branch_main_and_a_main_upstream(self):
        """Only a checked-out branch main that tracks some remote's main passes: not one that is not checked out, not
        another branch of a remote, not a local branch (the remote `.`), and no branch at all or a failed git."""
        self.assertTrue(tracks_main(0, "* origin refs/heads/main\n"))
        self.assertTrue(tracks_main(0, "* team/origin refs/heads/main"))
        for out in (
            "  origin refs/heads/main\n",
            "* origin refs/heads/develop\n",
            "* origin refs/heads/feature/main\n",
            "* . refs/heads/main\n",
            "*  \n",
            "",
        ):
            with self.subTest(out=out):
                self.assertFalse(tracks_main(0, out))
        self.assertFalse(tracks_main(1, "* origin refs/heads/main"))
        self.assertFalse(tracks_main(None, ""))

    def test_dirty_means_a_listed_change(self):
        """Any porcelain line is dirty; blank output is clean."""
        self.assertTrue(is_dirty(" M f.txt\n"))
        self.assertFalse(is_dirty("\n"))

    def test_merged_compares_head_before_and_after(self):
        """A moved HEAD is Pulled; the same HEAD, or one that cannot be read after the merge, is UpToDate."""
        self.assertEqual(merged(A, 0, B + "\n"), Pulled(A, B))
        self.assertEqual(merged(A, 0, A), UpToDate(A))
        self.assertEqual(merged(A, 0, "\n"), UpToDate(A))
        self.assertEqual(merged(A, 128, ""), UpToDate(A))
        self.assertEqual(merged(None, 128, ""), UpToDate(None))
        self.assertEqual(merged(None, 0, B), Pulled(None, B))


class WatchRounds(unittest.TestCase):
    """The remote-main watch's status and what a round does next."""

    def test_sync_state_per_outcome(self):
        """updated, current, blocked, error - one per outcome type."""
        self.assertEqual(
            [
                sync_state(o)
                for o in (Pulled(A, B), UpToDate(A), PullSkipped("diverged", A), PullFailed("status_failed", A))
            ],
            ["updated", "current", "blocked", "error"],
        )

    def test_after_pull_is_the_record_with_watch_state_and_time(self):
        """The pull's record, its state replaced by the watch's, checked_at last."""
        got = after_pull(PullSkipped("not_main", A), "2026-09-26T10:00:00+09:00")
        self.assertEqual(
            got,
            {
                "state": "blocked",
                "reason": "not_main",
                "head_before": A,
                "head_after": A,
                "checked_at": "2026-09-26T10:00:00+09:00",
            },
        )
        self.assertEqual(list(got), ["state", "reason", "head_before", "head_after", "checked_at"])

    def test_deferred_and_unexpected_are_merged_fields(self):
        """Both set state, reason and checked_at only, so the previous heads stay when merged."""
        self.assertEqual(deferred("t"), {"state": "deferred", "reason": "building", "checked_at": "t"})
        self.assertEqual(unexpected("t"), {"state": "error", "reason": "unexpected", "checked_at": "t"})

    def test_a_build_takes_a_rounds_pull_unless_the_refusal_is_the_rounds_own(self):
        """A pull that went through counts for a build after any round. A refusal counts after a round of the watch,
        which gives git its time, except the watch's rule not_main; after a round in a close's budget none does."""
        for outcome in (Pulled(A, B), UpToDate(A)):
            for in_budget in (False, True):
                with self.subTest(outcome=type(outcome).__name__, in_budget=in_budget):
                    self.assertTrue(concerns_builds(outcome, in_budget))
        for outcome in (PullSkipped("dirty", A), PullSkipped("not_git", None), PullFailed("fetch_timeout", A)):
            with self.subTest(reason=outcome.reason):
                self.assertTrue(concerns_builds(outcome, False))
                self.assertFalse(concerns_builds(outcome, True))
        for in_budget in (False, True):
            self.assertFalse(concerns_builds(PullSkipped("not_main", A), in_budget))

    def test_behind_reads_short_ids_and_missing_builds(self):
        """No head.txt, a build outside git ("-") or another commit is behind; a prefix of head is not."""
        self.assertTrue(behind(B, ""))
        self.assertTrue(behind(B, "-"))
        self.assertTrue(behind(B, "aaaaaaa"))
        self.assertFalse(behind(B, "bbbbbbb"))

    def test_needs_rebuild_after_a_fast_forward_or_when_behind(self):
        """Pulled rebuilds everything; UpToDate only what is behind; a refusal nothing."""
        self.assertTrue(needs_rebuild(Pulled(A, B), B, "bbbbbbb"))
        self.assertTrue(needs_rebuild(UpToDate(B), B, "aaaaaaa"))
        self.assertFalse(needs_rebuild(UpToDate(B), B, "bbbbbbb"))
        self.assertFalse(needs_rebuild(PullSkipped("dirty", A), A, ""))
        self.assertFalse(needs_rebuild(PullFailed("fetch_failed", A), A, ""))

    def test_a_figure_build_command_runs_when_it_is_due_after_a_pull_that_went_through(self):
        """A figure document's build command runs when it is due, after Pulled and UpToDate alike (a LaTeX rebuild's
        pull may have moved HEAD before the round); a command that is not due - it already ran for this commit,
        even if it failed - never runs again; a refusal never runs it."""
        for outcome in (Pulled(A, B), UpToDate(B)):
            with self.subTest(outcome=type(outcome).__name__):
                self.assertTrue(needs_figure_build(outcome, True))
                self.assertFalse(needs_figure_build(outcome, False))
        self.assertFalse(needs_figure_build(PullSkipped("dirty", A), True))
        self.assertFalse(needs_figure_build(PullFailed("fetch_failed", A), True))

    def test_settled_waits_for_every_document(self):
        """A running build or a document behind without a failure keeps "updating" (None)."""
        self.assertIsNone(settled(B, [Building()]))
        self.assertIsNone(settled(B, [Built("bbbbbbb", False), Built("aaaaaaa", False)]))

    def test_settled_current_when_all_built_from_head(self):
        """Every document built from the commit settles "current", even one whose older build failed."""
        self.assertEqual(settled(B, [Built("bbbbbbb", True)]), {"state": "current", "reason": None})
        self.assertEqual(settled(B, []), {"state": "current", "reason": None})

    def test_settled_error_when_a_document_behind_failed(self):
        """A document still behind with a failed build settles error/build_failed, even beside a running one."""
        self.assertEqual(settled(B, [Building(), Built("aaaaaaa", True)]), {"state": "error", "reason": "build_failed"})


if __name__ == "__main__":
    unittest.main()
