"""limn.sync.run - the --git-pull and remote-main watch shell: the pull against real temporary repositories, the shared
pull of several documents, and the watch's rounds and status, driven with no server.

The pure rules it applies are src/limn/sync/tests/test_pull.py. The server's wiring (a build's `pull`, GET /api/meta's sync, the
builds a round starts) is pinned through server.py at the end of this file (GitPullBuildIntegration,
AutomaticMainSync).

Run: uv run pytest -q src/limn/sync/tests/test_gitsync.py
"""

import ast
import contextlib
import inspect
import io
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from limn.builds import build_history_store, document_store, latex_build, manuscript_copy_service, source_mtime_store
from limn.builds.values import BuildOk
from limn.platform import git as gitrun
from limn.platform.process import end_group, run_logged
from limn.runtime.documents import Doc
from limn.security.access import LOCAL_ACTOR
from limn.sync import run as gitsync
from limn.sync.rules import Pulled, PullFailed, PullSkipped, UpToDate
from limn.sync.run import PullShare, SyncWatch, held_checkout, pull
from limn.sync.service import SyncContext, SyncService
from limn.sync.undo_service import before_merge, undo_merge

from helpers import Base, needs_tex, ps, set_config
from helpers_authority import post_authority
from helpers_old_git import old_git
from helpers_time import longer_limits

GITSYNC_PY = Path(gitsync.__file__)
A, B = "a" * 40, "b" * 40


class ModuleBoundary(unittest.TestCase):
    """gitsync.py sits below the server: settings, documents, runner and clock come in as arguments."""

    def test_imports_no_server_or_http_layer(self):
        """Of limn only the rules, where a commit's links lead and the undoing of a merge;
        no HTTP import. It runs git only through the runner it is given."""
        tree = ast.parse(GITSYNC_PY.read_text(encoding="utf-8"))
        modules = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        modules |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertEqual(
            {m for m in modules if m.startswith("limn")},
            {"limn.sync.link_service", "limn.sync.rules", "limn.sync.undo_service"},
        )
        self.assertFalse({"http", "http.server", "urllib", "subprocess"} & modules)

    def test_reads_no_server_global(self):
        """No run-argument object, document list or server helper is named in the module."""
        tree = ast.parse(GITSYNC_PY.read_text(encoding="utf-8"))
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        self.assertFalse(names & {"C", "DOCS", "cur_doc", "build_async", "multi_doc", "now_str", "_git"})

    def test_git_runs_without_a_shell(self):
        """The runner the server passes (limn.platform.git.git) goes through limn.platform.git.run_git, which takes a list and
        never a shell - the security contract of every pull step, whose arguments hold no request input
        (src/limn/platform/tests/test_gitrun.py pins run_git itself)."""
        src = inspect.getsource(gitrun.git)
        # The calls are read from the AST, not the source text, so the check does not depend on the call's layout.
        calls = {ast.unparse(n.func) for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Call)}
        self.assertIn("run_git", calls)
        self.assertFalse({"subprocess.run", "subprocess.Popen"} & calls)
        self.assertNotIn("shell=True", src)


class RealRepository(unittest.TestCase):
    """pull() against a temporary bare upstream and its clones - no real manuscript repository is used."""

    def setUp(self):
        """A bare upstream with one commit on main, HEAD pointing at main."""
        if not shutil.which("git"):
            self.skipTest("git not available")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.bare = self.root / "upstream.git"
        self._run(["git", "init", "--quiet", "--bare", str(self.bare)], self.root)
        # git packs the upstream's objects behind a push that brought many, and a clone that copies them then fails.
        self._run(["git", "config", "receive.autogc", "false"], self.bare)
        seed = self.root / "_seed"
        self._run(["git", "clone", "--quiet", str(self.bare), str(seed)], self.root)
        self._configure(seed)
        self._run(["git", "checkout", "--quiet", "-b", "main"], seed)
        (seed / "f.txt").write_text("seed\n", encoding="utf-8")
        self._run(["git", "add", "-A"], seed)
        self._run(["git", "commit", "--quiet", "-m", "seed"], seed)
        self._run(["git", "push", "--quiet", "-u", "origin", "main"], seed)
        self._run(["git", "symbolic-ref", "HEAD", "refs/heads/main"], self.bare)

    def tearDown(self):
        """Remove the repositories."""
        self.tmp.cleanup()

    def _run(self, args, cwd):
        """Run a setup command; its failure fails the test with git's output."""
        r = subprocess.run(args, cwd=str(cwd), capture_output=True, text=True, timeout=30, check=False)
        if r.returncode != 0:
            raise AssertionError("%s failed:\n%s%s" % (args, r.stdout, r.stderr))
        return r.stdout

    def _configure(self, d):
        """A committer identity for clone d."""
        self._run(["git", "config", "user.email", "t@example.com"], d)
        self._run(["git", "config", "user.name", "T"], d)

    def _clone(self, name):
        """A configured clone of the upstream."""
        d = self.root / name
        self._run(["git", "clone", "--quiet", str(self.bare), str(d)], self.root)
        self._configure(d)
        return d

    def _head(self, d):
        """d's HEAD commit."""
        return self._run(["git", "rev-parse", "HEAD"], d).strip()

    def _push_change(self, name, file="f.txt"):
        """Commit and push a change from another clone; returns the new upstream commit."""
        other = self._clone(name)
        (other / file).parent.mkdir(parents=True, exist_ok=True)
        (other / file).write_text("from %s\n" % name, encoding="utf-8")
        self._run(["git", "add", "-A"], other)
        self._run(["git", "commit", "--quiet", "-m", name], other)
        self._run(["git", "push", "--quiet"], other)
        return self._head(other)

    def test_git_has_tidied_the_repository_when_the_pull_is_over(self):
        """git packs loose objects after a fetch or a merge, by default behind the command. The build that asked for the
        pull copies the folder next, .git with it, and fails when files go away meanwhile: when the pull is over, they
        are packed already, and a pull that merges nothing leaves them as they are."""
        for dirty in (True, False):
            with self.subTest(dirty=dirty):
                d = self._clone("tidied-%s" % dirty)
                self._run(["git", "config", "gc.auto", "1"], d)
                self._run(["git", "config", "maintenance.geometric-repack.auto", "1"], d)  # git 2.54 and later
                many = d / ("many-%s" % dirty)
                many.mkdir()
                for n in range(600):
                    (many / str(n)).write_text("%d %s\n" % (n, dirty), encoding="utf-8")
                self._run(["git", "add", "-A"], d)
                self._run(["git", "-c", "gc.auto=0", "commit", "--quiet", "-m", "many files"], d)
                self._run(["git", "push", "--quiet"], d)
                self._push_change("other-%s" % dirty)
                if dirty:
                    (d / "f.txt").write_text("mine\n", encoding="utf-8")
                state = gitsync.pull(d, False, gitrun.git)
                loose = len(list((d / ".git" / "objects").glob("[0-9a-f][0-9a-f]/*")))
                time.sleep(0.5)
                self.assertEqual(len(list((d / ".git" / "objects").glob("[0-9a-f][0-9a-f]/*"))), loose)
                self.assertIsInstance(state, PullSkipped if dirty else Pulled)
                self.assertEqual(loose > 600, dirty)

    def test_the_log_says_in_gits_words_why_main_is_not_pulled(self):
        """A round that is refused writes git's own words to stderr once, not on every round, and again only when the
        reason is another; the account in a remote's URL stays out of them."""
        d = self._clone("logged")
        watch, err = SyncWatch(), io.StringIO()

        def round_() -> str:
            """What one round of the watch writes."""
            err.seek(0)
            err.truncate()
            with contextlib.redirect_stderr(err):
                watch.once([], True, lambda: pull(d, True, gitrun.git), PullShare(), lambda D: None, str, lambda D: "")
            return err.getvalue()

        self.assertEqual(round_(), "")
        config = d / ".git" / "config"
        good = config.read_text(encoding="utf-8")
        config.write_text(good + "[broken\n", encoding="utf-8")
        said = round_()
        self.assertTrue(said.startswith("main sync: not_git: fatal: bad config line"), said)
        self.assertEqual(said.count("\n"), 1)
        self.assertEqual(round_(), "")
        config.write_text(good, encoding="utf-8")
        self.assertEqual(round_(), "")
        self._run(["git", "remote", "set-url", "origin", "nosuch://alice:s3cret@example.com/x"], d)
        said = round_()
        self.assertTrue(said.startswith("main sync: fetch_failed: "), said)
        self.assertNotIn("s3cret", said)

    def test_not_git_outside_a_repository(self):
        """A plain folder is skipped with no heads; its record is the contract's not_git object."""
        plain = self.root / "plain"
        plain.mkdir()
        self.assertEqual(pull(plain, False, gitrun.git), PullSkipped("not_git", None))

    def test_pulled_when_upstream_advanced(self):
        """A new upstream commit is fast-forwarded: Pulled from the old HEAD to the pushed commit."""
        d = self._clone("c1")
        before = self._head(d)
        after = self._push_change("c2")
        self.assertEqual(pull(d, False, gitrun.git), Pulled(before, after))
        self.assertEqual(self._head(d), after)

    def test_a_folder_name_ending_in_a_space_is_pulled_itself(self):
        """Another repository beside it bears the same name without the space: that one is left alone."""
        beside, d = self._clone("paper"), self._clone("paper ")
        before = self._head(d)
        after = self._push_change("c2")
        self.assertEqual(pull(d, False, gitrun.git), Pulled(before, after))
        self.assertEqual((self._head(d), self._head(beside)), (after, before))

    def test_up_to_date_when_no_new_commits(self):
        """Nothing new upstream: UpToDate at HEAD."""
        d = self._clone("c3")
        self.assertEqual(pull(d, False, gitrun.git), UpToDate(self._head(d)))

    def test_main_only_skips_a_feature_branch(self):
        """The watch (main_only) never fast-forwards another branch, even one with an upstream."""
        d = self._clone("feature")
        self._run(["git", "checkout", "--quiet", "-b", "feature"], d)
        self._run(["git", "push", "--quiet", "-u", "origin", "feature"], d)
        self.assertEqual(pull(d, True, gitrun.git), PullSkipped("not_main", self._head(d)))

    def test_main_only_skips_main_that_follows_another_branch(self):
        """The upstream has to be a remote's main itself: a remote branch or a local one whose name only ends in /main
        is another branch, and the watch leaves the checkout where it is."""
        d = self._clone("follows")
        self._run(["git", "checkout", "--quiet", "-b", "local/main"], d)
        self._run(["git", "commit", "--quiet", "--allow-empty", "-m", "ahead"], d)
        self._run(["git", "push", "--quiet", "origin", "local/main:feature/main"], d)
        self._run(["git", "checkout", "--quiet", "main"], d)
        before = self._head(d)
        for upstream in ("origin/feature/main", "local/main"):
            with self.subTest(upstream=upstream):
                self._run(["git", "branch", "--quiet", "-u", upstream], d)
                self.assertEqual(pull(d, True, gitrun.git), PullSkipped("not_main", before))
                self.assertEqual(self._head(d), before)

    def test_main_only_pulls_from_a_remote_whose_name_holds_a_slash(self):
        """team/origin's main is a remote's main."""
        d = self._clone("named")
        self._run(["git", "remote", "rename", "origin", "team/origin"], d)
        before = self._head(d)
        after = self._push_change("named2")
        self.assertEqual(pull(d, True, gitrun.git), Pulled(before, after))

    def test_main_only_pulls_main(self):
        """On main tracking origin/main the watch fast-forwards like a build's pull."""
        d = self._clone("c9")
        before = self._head(d)
        after = self._push_change("c10")
        self.assertEqual(pull(d, True, gitrun.git), Pulled(before, after))

    def test_dirty_tree_is_skipped_and_left_alone(self):
        """A modified tracked file stops the pull before the merge; the file keeps its local text."""
        d = self._clone("c4")
        self._push_change("c4b")
        (d / "f.txt").write_text("locally modified\n", encoding="utf-8")
        before = self._head(d)
        self.assertEqual(pull(d, False, gitrun.git), PullSkipped("dirty", before))
        self.assertEqual((d / "f.txt").read_text(encoding="utf-8"), "locally modified\n")

    def test_diverged_history_is_skipped(self):
        """A local commit plus a different upstream commit cannot fast-forward: skipped, HEAD unchanged."""
        d = self._clone("c5")
        (d / "f.txt").write_text("local change\n", encoding="utf-8")
        self._run(["git", "add", "-A"], d)
        self._run(["git", "commit", "--quiet", "-m", "local-only"], d)
        self._push_change("c6", "g.txt")
        before = self._head(d)
        self.assertEqual(pull(d, False, gitrun.git), PullSkipped("diverged", before))
        self.assertEqual(self._head(d), before)

    def test_a_lock_left_in_the_repository_is_not_divergence(self):
        """A fast-forward that a leftover .git/index.lock stops (a git killed mid-write) is error:locked, not
        skipped:diverged: the history can fast-forward, the repository cannot be written."""
        d = self._clone("c5l")
        self._push_change("c6l", "g.txt")
        (d / ".git" / "index.lock").write_text("", encoding="utf-8")
        before = self._head(d)
        self.assertEqual(pull(d, False, gitrun.git), PullFailed("locked", before))
        self.assertEqual(self._head(d), before)

    def test_a_lock_left_on_head_or_the_branch_stops_the_pull_before_it_writes_a_file(self):
        """git takes these locks only after it has written the checkout: the pull looks for them first, so that no new
        file is left under the old commit. Gone, the pull goes through. A linked worktree has a HEAD of its own."""
        d = self._clone("c24")
        linked = self.root / "linked"
        self._run(["git", "worktree", "add", "--quiet", "-b", "linked", str(linked), "origin/main"], d)
        git_dir = d / ".git"
        cases = (
            (d, git_dir / "HEAD.lock"),
            (d, git_dir / "refs" / "heads" / "main.lock"),
            (linked, git_dir / "worktrees" / "linked" / "HEAD.lock"),
            (linked, git_dir / "refs" / "heads" / "linked.lock"),
        )
        for n, (checkout, lock) in enumerate(cases):
            with self.subTest(checkout=checkout.name, lock=lock.name):
                old, new = self._head(checkout), self._push_change("lock%d" % n)
                lock.touch()
                self.assertEqual(pull(checkout, False, gitrun.git), PullFailed("locked", old))
                self.assertEqual((self._head(checkout), self._changes(checkout)), (old, ""))
                lock.unlink()
                self.assertEqual(pull(checkout, False, gitrun.git), Pulled(old, new))

    def test_a_lock_on_head_hides_neither_that_nothing_is_new_nor_a_divergence(self):
        """A pull that would move nothing is not in the lock's way: it is up to date, or diverged, as without one."""
        d = self._clone("c25")
        lock = d / ".git" / "HEAD.lock"
        lock.touch()
        self.assertEqual(pull(d, True, gitrun.git), UpToDate(self._head(d)))
        lock.unlink()
        self._run(["git", "commit", "--quiet", "--allow-empty", "-m", "mine"], d)
        self._push_change("c26")
        lock.touch()
        self.assertEqual(pull(d, True, gitrun.git), PullSkipped("diverged", self._head(d)))

    def test_a_fast_forward_refused_for_another_reason_is_merge_failed(self):
        """An untracked file the upstream commit would overwrite stops the fast-forward though the history allows it:
        error:merge_failed, and the file is left alone."""
        d = self._clone("c5u")
        self._push_change("c6u", "g.txt")
        (d / "g.txt").write_text("untracked here\n", encoding="utf-8")
        before = self._head(d)
        self.assertEqual(pull(d, False, gitrun.git), PullFailed("merge_failed", before))
        self.assertEqual((d / "g.txt").read_text(encoding="utf-8"), "untracked here\n")

    def _refused_over_ignored(self, name, pattern, theirs, mine):
        """Clone, let git ignore `pattern` there (.git/info/exclude), push `theirs` from another clone and write "mine"
        at `mine` in the first; the pull must refuse with error:merge_failed, keep HEAD and leave the file's text."""
        d = self._clone(name)
        (d / ".git" / "info" / "exclude").write_text(pattern + "\n", encoding="utf-8")
        self._push_change(name + "-up", theirs)
        kept = d / mine
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_text("mine\n", encoding="utf-8")
        before = self._head(d)
        self.assertEqual(self._run(["git", "status", "--porcelain"], d), "", "the file must be ignored")
        self.assertEqual(pull(d, False, gitrun.git), PullFailed("merge_failed", before))
        self.assertEqual(self._head(d), before)
        self.assertEqual(kept.read_text(encoding="utf-8"), "mine\n")

    def test_an_ignored_file_the_upstream_starts_tracking_is_kept(self):
        """A file git ignores is refused over like an untracked one: at the same path, inside an ignored folder, where
        the upstream needs a folder, and where the upstream puts a file in place of the folder holding it."""
        for name, pattern, theirs, mine in (
            ("ig-same", "notes.txt", "notes.txt", "notes.txt"),
            ("ig-inside", "out/", "out/a.txt", "out/a.txt"),
            ("ig-file-for-folder", "cache", "cache/a.txt", "cache"),
            ("ig-folder-for-file", "store", "store", "store/deep/a.txt"),
        ):
            with self.subTest(name):
                self._refused_over_ignored(name, pattern, theirs, mine)

    def test_an_ignored_file_differing_only_in_case_is_kept(self):
        """Where file names ignore case, an upstream file whose name differs only in case is the same file."""
        (self.root / "Probe").write_text("", encoding="utf-8")
        if not (self.root / "probe").exists():
            self.skipTest("the file system tells case apart: the two names are two files")
        self._refused_over_ignored("ig-case", "notes.txt", "Notes.txt", "notes.txt")

    def test_ignored_files_the_upstream_does_not_touch_do_not_stop_the_pull(self):
        """An ignored file beside a newly tracked one in the same folder stays, and the fast-forward goes through."""
        d = self._clone("ig-beside")
        (d / ".git" / "info" / "exclude").write_text("out/\n", encoding="utf-8")
        before, after = self._head(d), self._push_change("ig-beside-up", "out/a.txt")
        (d / "out").mkdir()
        (d / "out" / "b.txt").write_text("mine\n", encoding="utf-8")
        self.assertEqual(pull(d, False, gitrun.git), Pulled(before, after))
        self.assertEqual((d / "out" / "b.txt").read_text(encoding="utf-8"), "mine\n")
        self.assertTrue((d / "out" / "a.txt").exists())

    def test_a_submodule_takes_no_part_in_the_pull(self):
        """The pull moves the manuscript's repository and leaves its submodule on the old commit. That is the pull's own
        doing, not a local change: the next commit is pulled too, even when the submodule's remote cannot be reached."""
        figures = self.root / "figures.git"
        self._run(["git", "clone", "--quiet", "--bare", str(self.bare), str(figures)], self.root)
        local = ["git", "-c", "protocol.file.allow=always"]
        author = self._clone("author")
        self._run([*local, "submodule", "--quiet", "add", str(figures), "figs"], author)
        self._run(["git", "commit", "--quiet", "-am", "add the figures"], author)
        self._run(["git", "push", "--quiet"], author)
        d = self.root / "d"
        self._run([*local, "clone", "--quiet", "--recurse-submodules", str(self.bare), str(d)], self.root)
        figures.rename(self.root / "moved.git")
        before, figures_commit = self._head(d), self._head(d / "figs")

        self._configure(author / "figs")
        self._run(["git", "commit", "--quiet", "--allow-empty", "-m", "new figure"], author / "figs")
        self._run(["git", "commit", "--quiet", "-am", "point at the new figure"], author)
        self._run(["git", "push", "--quiet"], author)
        pointed = self._head(author)
        self.assertEqual(pull(d, False, gitrun.git), Pulled(before, pointed))
        self.assertEqual(pull(d, False, gitrun.git), UpToDate(pointed))
        later = self._push_change("later")
        self.assertEqual(pull(d, False, gitrun.git), Pulled(pointed, later))
        self.assertEqual(self._head(d / "figs"), figures_commit)

    def test_no_upstream_is_skipped(self):
        """A branch without @{u} is skipped."""
        d = self._clone("c7")
        self._run(["git", "checkout", "--quiet", "-b", "untracked"], d)
        self.assertEqual(pull(d, False, gitrun.git), PullSkipped("no_upstream", self._head(d)))

    def test_a_branch_the_remote_no_longer_has_is_no_upstream(self):
        """The remote renamed main to trunk: the tracking ref in the clone stays, and with it an upstream that never
        gets a new commit. The watch and a build both say no_upstream, from a linked worktree too; the person's ref is
        not pruned, and the pull goes on once the branch is back."""
        d, old = self._clone("c18"), self._head(self.root / "_seed")
        linked = self.root / "linked"
        self._run(["git", "worktree", "add", "--quiet", "-b", "linked", str(linked), "origin/main"], d)
        self._run(["git", "branch", "-m", "main", "trunk"], self.bare)
        for checkout, main_only in ((d, True), (d, False), (linked, False)):
            with self.subTest(checkout=checkout.name, main_only=main_only):
                self.assertEqual(pull(checkout, main_only, gitrun.git), PullSkipped("no_upstream", old))
        self.assertEqual(self._run(["git", "rev-parse", "origin/main"], d).strip(), old)
        self._run(["git", "branch", "-m", "trunk", "main"], self.bare)
        self.assertEqual(pull(d, True, gitrun.git), UpToDate(old))
        new = self._push_change("c19")
        self.assertEqual(pull(d, True, gitrun.git), Pulled(old, new))

    def test_a_remote_left_with_no_branch_is_no_upstream(self):
        """A remote that was made anew and is still empty has no main either."""
        d = self._clone("c20")
        shutil.rmtree(self.bare)
        self._run(["git", "init", "--quiet", "--bare", str(self.bare)], self.root)
        self.assertEqual(pull(d, True, gitrun.git), PullSkipped("no_upstream", self._head(d)))

    def test_a_merged_topic_branch_deleted_on_the_remote_is_still_not_main_to_the_watch(self):
        """The checkout is on another branch, whatever became of that branch: that is what a person has to change. A
        build, which pulls any branch, says that there is nothing to pull it from."""
        d = self._clone("c21")
        self._run(["git", "checkout", "--quiet", "-b", "topic"], d)
        self._run(["git", "push", "--quiet", "-u", "origin", "topic"], d)
        self._run(["git", "branch", "-D", "topic"], self.bare)
        self.assertEqual(pull(d, True, gitrun.git), PullSkipped("not_main", self._head(d)))
        self.assertEqual(pull(d, False, gitrun.git), PullSkipped("no_upstream", self._head(d)))

    def test_an_upstream_pushed_back_to_an_older_commit_brings_nothing_new(self):
        """The branch is there, and all it holds is in the checkout: up to date, and HEAD stays where it is."""
        self._push_change("c22")
        d = self._clone("c23")
        seed = self.root / "_seed"
        self._run(["git", "push", "--quiet", "--force", "origin", "main"], seed)
        self.assertNotEqual(self._head(d), self._head(seed))
        self.assertEqual(pull(d, True, gitrun.git), UpToDate(self._head(d)))

    def test_repo_root_found_from_a_subfolder(self):
        """--manuscript may be a folder inside the repository."""
        d = self._clone("c8")
        sub = d / "manuscript" / "1st"
        sub.mkdir(parents=True)
        self.assertEqual(pull(sub, False, gitrun.git), UpToDate(self._head(d)))

    def test_fetch_failure_when_the_remote_is_gone(self):
        """An unreachable remote is error:fetch_failed, and nothing else is tried."""
        d = self._clone("c11")
        shutil.rmtree(self.bare)
        self.assertEqual(pull(d, False, gitrun.git), PullFailed("fetch_failed", self._head(d)))

    def _halting_remote(self, d, then=""):
        """Give d a remote with a new commit that sends the first part of its pack and then, by `then`, breaks off
        ("break") or waits until the file this returns is there, and sends the rest. git keeps what it receives in a
        file from the first object on (fetch.unpackLimit)."""
        goes_on, sender = self.root / "goes-on", self.root / "halting-upload-pack"
        sender.write_text(
            "#!%s\n"
            "import os, subprocess, sys, time\n"
            "breaks = sys.argv[1] == 'break'\n"
            "pack = subprocess.Popen(['git', 'upload-pack', sys.argv[-1]], stdout=subprocess.PIPE)\n"
            "sent, until = 0, time.monotonic() + 40\n"
            "while data := os.read(pack.stdout.fileno(), 65536):\n"
            "    sent += os.write(1, data)\n"
            "    if sent > 200_000 and breaks:\n"
            "        sys.exit(1)\n"
            "    while sent > 200_000 and not os.path.exists(%r) and time.monotonic() < until:\n"
            "        time.sleep(0.05)\n" % (sys.executable, str(goes_on)),
            encoding="utf-8",
        )
        sender.chmod(0o755)
        self._run(["git", "config", "remote.origin.uploadpack", ("%s %s" % (sender, then)).strip()], d)
        self._run(["git", "config", "fetch.unpackLimit", "1"], d)
        self._push_figure(1_000_000)
        return goes_on

    def _slow_remote(self, d):
        """Give d a remote with a new commit of one 3 MB figure, whose pack takes five seconds to arrive."""
        sender = self.root / "slow-upload-pack"
        sender.write_text(
            "#!%s\n"
            "import os, subprocess, sys, time\n"
            "pack = subprocess.Popen(['git', 'upload-pack', sys.argv[-1]], stdout=subprocess.PIPE)\n"
            "while data := os.read(pack.stdout.fileno(), 60_000):\n"
            "    os.write(1, data)\n"
            "    time.sleep(len(data) / 600_000)\n" % sys.executable,
            encoding="utf-8",
        )
        sender.chmod(0o755)
        self._run(["git", "config", "remote.origin.uploadpack", str(sender)], d)
        self._push_figure(3_000_000)

    def _push_figure(self, size):
        """Push a commit that adds a figure of so many bytes, which do not compress."""
        other = self._clone("large-%d" % size)
        (other / "figure.bin").write_bytes(os.urandom(size))
        self._run(["git", "add", "-A"], other)
        self._run(["git", "commit", "--quiet", "-m", "a large figure"], other)
        self._run(["git", "push", "--quiet"], other)

    def test_what_an_unfinished_fetch_received_goes_ten_minutes_later(self):
        """The part of a pack a fetch had received when it ended stays while a git may still be writing it and goes
        with the first pull ten minutes after the last write - a round a minute would fill the disk - from a linked
        worktree too, whose packs are its repository's. The pull that gets through leaves none that old either."""
        d = self._clone("c12")
        linked = self.root / "linked"
        self._run(["git", "worktree", "add", "--quiet", "-b", "linked", str(linked), "origin/main"], d)
        self._halting_remote(d, then="break")
        packs = d / ".git" / "objects" / "pack"

        def unfinished():
            """The names of the packs still being received, or given up."""
            return {p.name for p in packs.glob("tmp_*")}

        def last_written(name, seconds_ago):
            """Make the file look last written then."""
            os.utime(packs / name, (time.time() - seconds_ago,) * 2)

        self.assertEqual(pull(d, False, gitrun.git), PullFailed("fetch_failed", self._head(d)))
        (first,) = unfinished()
        last_written(first, 590)
        self.assertEqual(pull(d, False, gitrun.git), PullFailed("fetch_failed", self._head(d)))
        self.assertIn(first, unfinished())
        (second,) = unfinished() - {first}
        last_written(first, 610)
        self.assertEqual(pull(linked, False, gitrun.git), PullFailed("fetch_failed", self._head(linked)))
        self.assertNotIn(first, unfinished())
        self.assertIn(second, unfinished())
        for name in unfinished():
            last_written(name, 610)
        self._run(["git", "config", "--unset", "remote.origin.uploadpack"], d)
        self.assertIsInstance(pull(d, False, gitrun.git), Pulled)
        self.assertEqual(unfinished(), set())

    def test_a_fetch_someone_else_started_meanwhile_still_finishes(self):
        """A person who sees that a large commit does not arrive fetches it themselves. The pull whose own fetch runs
        out of time during theirs, and the pull after it, leave alone what their git is still receiving."""
        d = self._clone("c13")
        goes_on = self._halting_remote(d)
        packs = d / ".git" / "objects" / "pack"
        theirs = []

        def hurried(args, cwd):
            """The real git, given two seconds; the first fetch begins once theirs is receiving."""
            if "fetch" in args and not theirs:
                theirs.append(
                    subprocess.Popen(
                        ["git", "fetch", "--quiet"],
                        cwd=str(d),
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        start_new_session=True,
                    )
                )
                until = time.monotonic() + 30
                while not list(packs.glob("tmp_pack_*")) and time.monotonic() < until:
                    time.sleep(0.02)
            return gitrun.git(args, cwd, timeout=2)

        try:
            for _ in range(2):
                self.assertEqual(pull(d, False, hurried), PullFailed("fetch_timeout", self._head(d)))
            goes_on.touch()
            said, _ = theirs[0].communicate(timeout=30)
            self.assertEqual((theirs[0].returncode, said), (0, ""))
            self.assertIsInstance(pull(d, False, gitrun.git), Pulled)
        finally:
            for process in theirs:
                if process.poll() is None:
                    end_group(process)

    def _watching(self, d, docs, share, long_fetch):
        """A sync service on d that starts no build, whose ordinary fetches have a second. long_fetch is set while the
        watch's long fetch runs."""
        watch = SyncWatch()

        def hurried(args, cwd, timeout=30):
            """The real git, with less time for a fetch."""
            return gitrun.git(args, cwd, timeout=1 if "fetch" in args else timeout)

        def patient(stop, args, cwd, timeout, silence):
            """The real long git, seen from outside."""
            long_fetch.set()
            try:
                return gitrun.git_until(stop, args, cwd, timeout, silence)
            finally:
                long_fetch.clear()

        return SyncService(
            lambda: SyncContext(
                manuscript=d,
                enabled=True,
                docs=docs,
                share=share,
                watch=watch,
                start_build=lambda doc: None,
                last_failed=lambda doc: False,
                built_head=lambda doc: "",
                refresh_now=lambda doc, wait: None,
                git=hurried,
                git_until=patient,
                writing=contextlib.nullcontext,
                refresh_budget=5.0,
            )
        )

    def _until(self, true, seconds=20):
        """Wait until true() holds, at most `seconds`; whether it does."""
        until = time.monotonic() + seconds
        while not true() and time.monotonic() < until:
            time.sleep(0.02)
        return true()

    def test_the_watch_brings_in_a_commit_that_needs_longer_than_a_fetch_has(self):
        """A large commit over a slow line: after the round whose fetch ran out of time the watch fetches on without
        the locks, and the round right after it pulls. Until then builds are free to run, a build and a close pull as
        ever and end in the same timeout, and the status goes on saying fetch_timeout."""
        d, doc = self._clone("c27"), FakeDoc(self.root)
        share, stop, long_fetch = PullShare(), threading.Event(), threading.Event()
        goes_on = self._halting_remote(d)
        old, new = self._head(d), self._head(self.root / "large-1000000")
        service = self._watching(d, [doc, FakeDoc(self.root)], share, long_fetch)
        watching = threading.Thread(target=service.watch, args=(stop,), daemon=True)
        watching.start()
        try:
            self.assertTrue(long_fetch.wait(20))
            self.assertFalse(doc.lock.locked() or share.lock.locked())
            timed_out = {"state": "error", "reason": "fetch_timeout", "head_before": old, "head_after": old}
            with service.checkout() as record:
                self.assertEqual({key: record[key] for key in timed_out}, timed_out)
            service.refresh_watched("none")
            status = service.status()
            self.assertEqual({key: status[key] for key in timed_out}, timed_out)
            self.assertTrue(long_fetch.is_set())
            goes_on.touch()
            self.assertTrue(self._until(lambda: self._head(d) == new))
            self.assertTrue(self._until(lambda: service.status()["head_after"] == new))
            self.assertEqual(self._changes(d), "")
        finally:
            goes_on.touch()
            stop.set()
            watching.join(20)

    def test_a_long_fetch_goes_on_while_something_arrives_and_ends_when_nothing_does(self):
        """One large figure over a slow line takes longer than the fetch may be silent, and git reports each second of
        it: it gets through. On a line that is gone the fetch ends after that silence, not after its ten minutes."""
        slow, gone = self._clone("c31"), self._clone("c32")
        self._slow_remote(slow)
        goes_on = self._halting_remote(gone)
        for d, delivers in ((slow, True), (gone, False)):
            with self.subTest(delivers=delivers), mock.patch.object(gitsync, "FETCH_SILENCE_S", 3):
                began = time.monotonic()
                self.assertEqual(gitsync.fetch_ahead(d, gitrun.git_until, threading.Event()), delivers)
                self.assertTrue(3 <= time.monotonic() - began < 20)
        goes_on.touch()

    def test_an_older_git_makes_the_long_fetch_too(self):
        """git before 2.29 cannot be told to leave FETCH_HEAD alone: it brings the commit in all the same."""
        d, other = self._clone("c33"), self._clone("c34")
        (other / "new.tex").write_text("new", encoding="utf-8")
        self._run(["git", "add", "-A"], other)
        self._run(["git", "commit", "--quiet", "-m", "new"], other)
        self._run(["git", "push", "--quiet"], other)
        with old_git():
            self.assertTrue(gitsync.fetch_ahead(d, gitrun.git_until, threading.Event()))
        self.assertEqual(self._run(["git", "rev-parse", "@{u}"], d).strip(), self._head(other))

    def test_a_server_that_stops_takes_the_long_fetch_along(self):
        """The watch's thread ends as soon as it is told to, not when the fetch it is waiting for does."""
        d, stop, long_fetch = self._clone("c28"), threading.Event(), threading.Event()
        goes_on = self._halting_remote(d)
        service = self._watching(d, [FakeDoc(self.root)], PullShare(), long_fetch)
        watching = threading.Thread(target=service.watch, args=(stop,), daemon=True)
        watching.start()
        try:
            self.assertTrue(long_fetch.wait(20))
            stop.set()
            watching.join(5)
            self.assertFalse(watching.is_alive() or long_fetch.is_set())
        finally:
            goes_on.touch()

    def test_a_remote_that_never_delivers_is_asked_once_more_a_round(self):
        """When the long fetch does not get through either, no round is made right after it: the next one comes at its
        time, with the status as the last round left it."""
        rounds, stop = [], threading.Event()

        def once():
            """A round whose fetch ran out of time."""
            rounds.append("round")
            return {"state": "error", "reason": "fetch_timeout"}

        def fetch():
            """A long fetch that fails, the second time as the server stops."""
            rounds.append("fetch")
            if rounds.count("fetch") == 2:
                stop.set()
            return False

        SyncWatch().watch(stop, 0.01, once, lambda: "T", fetch)
        self.assertEqual(rounds, ["round", "fetch", "round", "fetch"])

    def _slow_to_check_out(self, d):
        """An upstream commit with three files, each of which d takes a second to write (a smudge filter, as Git LFS
        installs one)."""
        self._run(["git", "config", "filter.slow.smudge", "sleep 1; cat"], d)
        (d / ".git" / "info" / "attributes").write_text("*.dat filter=slow\n", encoding="utf-8")
        other = self._clone("figures")
        for name in "abc":
            (other / (name + ".dat")).write_text(name, encoding="utf-8")
        self._run(["git", "add", "-A"], other)
        self._run(["git", "commit", "--quiet", "-m", "three figures"], other)
        self._run(["git", "push", "--quiet"], other)
        return self._head(other)

    def _changes(self, d):
        """What git status lists in d, files git does not track included."""
        return self._run(["git", "status", "--porcelain"], d)

    def test_a_merge_slower_than_the_other_git_calls_may_be_is_not_stopped_half_way(self):
        """Writing the checkout takes longer than a git call usually has (here 1.5 s): the merge ends, and no mixture
        of old and new files, which every later pull would take for somebody's work, is left."""
        d = self._clone("c14")
        new = self._slow_to_check_out(d)

        def usual(args, cwd, timeout=None):
            """The real git; a merge that names no limit of its own has the usual one."""
            return gitrun.git(args, cwd, timeout=timeout or (1.5 if "merge" in args else 30))

        self.assertEqual(pull(d, True, usual), Pulled(self._head(self.root / "_seed"), new))
        self.assertEqual((self._head(d), self._changes(d)), (new, ""))

    def test_the_merge_options_a_person_set_for_the_branch_never_make_limn_write_history(self):
        """branch.<name>.mergeOptions belongs to the merges a person makes. With a strategy in it git answers --ff-only
        with a merge commit that can drop the upstream's text, and with --squash it leaves the change staged: a pull
        fast-forwards all the same, and the index and the files are the upstream's."""
        for number, options in enumerate(("--strategy=ours", "--no-ff --squash --no-commit", "--no-commit")):
            with self.subTest(options=options):
                d = self._clone("options%d" % number)
                self._run(["git", "config", "branch.main.mergeOptions", options], d)
                before = self._head(d)
                after = self._push_change("theirs%d" % number)
                self.assertEqual(pull(d, True, gitrun.git), Pulled(before, after))
                self.assertEqual((self._head(d), self._changes(d)), (after, ""))
                self.assertEqual((d / "f.txt").read_text(encoding="utf-8"), "from theirs%d\n" % number)

    def _filtered_upstream(self, d):
        """An upstream commit that d cannot check out: it changes f.txt, removes gone.txt, adds a/new.txt and then a
        figure whose smudge filter fails in d until the file `filter` exists beside it (Git LFS without its server).
        Returns the commit."""
        other = self._clone("figures")
        (other / "gone.txt").write_text("to be removed\n", encoding="utf-8")
        self._run(["git", "add", "-A"], other)
        self._run(["git", "commit", "--quiet", "-m", "a file"], other)
        self._run(["git", "push", "--quiet"], other)
        self._run(["git", "pull", "--quiet", "--ff-only"], d)
        self._run(["git", "config", "filter.far.smudge", "test -e ../filter && cat"], d)
        self._run(["git", "config", "filter.far.clean", "cat"], d)
        self._run(["git", "config", "filter.far.required", "true"], d)
        (other / ".gitattributes").write_text("*.dat filter=far\n", encoding="utf-8")
        (other / "f.txt").write_text("theirs\n", encoding="utf-8")
        (other / "gone.txt").unlink()
        (other / "a").mkdir()
        (other / "a" / "new.txt").write_text("new\n", encoding="utf-8")
        (other / "z.dat").write_text("figure\n", encoding="utf-8")
        self._run(["git", "add", "-A"], other)
        self._run(["git", "commit", "--quiet", "-m", "a figure"], other)
        self._run(["git", "push", "--quiet"], other)
        return self._head(other)

    def test_a_merge_that_breaks_off_leaves_the_checkout_as_it_was_and_is_made_later(self):
        """git writes files until one fails and leaves them there: new text under the old commit, which every later
        pull takes for somebody's work. The files are put back with the times they had, so nothing looks edited, and
        the pull goes through as soon as the filter does."""
        d = self._clone("c17")
        new = self._filtered_upstream(d)
        before, written = self._head(d), (d / "f.txt").stat().st_mtime_ns
        self.assertEqual(pull(d, True, gitrun.git), PullFailed("merge_failed", before))
        self.assertEqual((self._head(d), self._changes(d)), (before, ""))
        self.assertEqual(sorted(p.name for p in d.iterdir()), [".git", "f.txt", "gone.txt"])
        self.assertEqual((d / "f.txt").stat().st_mtime_ns, written)
        (self.root / "filter").touch()
        self.assertEqual(pull(d, True, gitrun.git), Pulled(before, new))
        self.assertEqual(self._changes(d), "")

    def test_a_figure_git_can_neither_read_nor_write_keeps_no_other_file_back(self):
        """The upstream changes figures whose filter now fails both ways: git gives up a whole list of files at the first
        of them, when it reads them and when it writes them. The texts beside them are put back all the same."""
        d, other, works = self._clone("c23"), self._clone("figures"), self.root / "filter"
        works.touch()
        for at in (d, other):
            for way in ("smudge", "clean"):
                self._run(["git", "config", f"filter.far.{way}", "test -e ../filter && cat"], at)
            self._run(["git", "config", "filter.far.required", "true"], at)
        (other / ".gitattributes").write_text("*.dat filter=far\n", encoding="utf-8")
        for name in ("a.txt", "b.dat", "c.dat", "gone.txt"):
            (other / name).write_text("old\n", encoding="utf-8")
        self._run(["git", "add", "-A"], other)
        self._run(["git", "commit", "--quiet", "-m", "figures"], other)
        self._run(["git", "push", "--quiet"], other)
        self._run(["git", "pull", "--quiet", "--ff-only"], d)
        for path in d.glob("*.*"):
            os.utime(path, (1_000_000_000, 1_000_000_000))
        self._run(["git", "update-index", "--refresh"], d)  # so that git tells by the time that c.dat is as it was
        for name in ("a.txt", "b.dat", "c.dat"):
            (other / name).write_text("theirs\n", encoding="utf-8")
        (other / "gone.txt").unlink()
        self._run(["git", "commit", "--quiet", "-am", "new figures"], other)
        self._run(["git", "push", "--quiet"], other)
        works.unlink()
        self.assertEqual(pull(d, True, gitrun.git).reason, "merge_failed")
        self.assertEqual([(d / name).read_text(encoding="utf-8") for name in ("a.txt", "gone.txt")], ["old\n"] * 2)
        self.assertEqual(self._changes(d), " D b.dat\n")

    def test_a_file_of_a_person_outlives_a_merge_that_breaks_off(self):
        """What the merge did not write is nobody's to put back: a file that lay in the way with the upstream's very
        text, and one saved over the merge's while it was at work."""
        d = self._clone("c18")
        self._filtered_upstream(d)
        (d / "a").mkdir()
        (d / "a" / "new.txt").write_text("new\n", encoding="utf-8")
        self.assertEqual(pull(d, True, gitrun.git).reason, "merge_failed")
        self.assertEqual((d / "a" / "new.txt").read_text(encoding="utf-8"), "new\n")
        (d / "a" / "new.txt").unlink()

        def saved_over(args, cwd, timeout=30):
            """The real git; somebody saves f.txt as the merge ends."""
            answer = gitrun.git(args, cwd, timeout=timeout)
            if "merge" in args:
                (d / "f.txt").write_text("mine\n", encoding="utf-8")
            return answer

        self.assertEqual(pull(d, True, saved_over).reason, "merge_failed")
        self.assertEqual((d / "f.txt").read_text(encoding="utf-8"), "mine\n")
        self.assertEqual(self._changes(d), " M f.txt\n")

    def test_links_and_converted_line_ends_go_back_too(self):
        """A symbolic link and a file git writes with CRLF (core.autocrlf) are told by the blob they stand for, not by
        their bytes: neither is taken for a person's work."""
        d = self._clone("c20")
        self._run(["git", "config", "core.autocrlf", "true"], d)
        self._filtered_upstream(d)
        (d / "f.txt").unlink()
        self._run(["git", "checkout", "--", "f.txt"], d)
        self.assertEqual((d / "f.txt").read_bytes(), b"seed\r\n")
        other = self.root / "figures"
        (other / "f.txt").unlink()
        (other / "f.txt").symlink_to("gone.txt")
        (other / "lines.txt").write_text("one\ntwo\n", encoding="utf-8")
        self._run(["git", "add", "-A"], other)
        self._run(["git", "commit", "--quiet", "-m", "a link"], other)
        self._run(["git", "push", "--quiet"], other)
        self.assertEqual(pull(d, True, gitrun.git).reason, "merge_failed")
        self.assertEqual(self._changes(d), "")
        self.assertEqual(
            [(d / name).read_bytes() for name in ("f.txt", "gone.txt")], [b"seed\r\n", b"to be removed\r\n"]
        )

    def test_a_link_goes_back_in_a_repository_with_sha256_names(self):
        """The blob a symbolic link stands for is named as the repository names its objects (--object-format=sha256)."""
        d = self.root / "c22"
        try:
            self._run(["git", "init", "--quiet", "-b", "main", "--object-format=sha256", str(d)], self.root)
        except AssertionError:
            self.skipTest("this git has no SHA-256 repositories")
        self._configure(d)
        (d / "f.txt").write_text("seed\n", encoding="utf-8")
        self._run(["git", "add", "-A"], d)
        self._run(["git", "commit", "--quiet", "-m", "a file"], d)
        self._run(["git", "branch", "next"], d)
        self._run(["git", "checkout", "--quiet", "next"], d)
        (d / "f.txt").unlink()
        (d / "f.txt").symlink_to("gone.txt")
        self._run(["git", "commit", "--quiet", "-am", "a link"], d)
        self._run(["git", "checkout", "--quiet", "main"], d)
        self._run(["git", "branch", "--quiet", "--set-upstream-to=next"], d)
        before = before_merge(gitrun.git, str(d), self._head(d))
        (d / "f.txt").unlink()
        (d / "f.txt").symlink_to("gone.txt")  # what a merge writes before it breaks off at a later file
        undo_merge(gitrun.git, str(d), before)
        self.assertEqual(self._changes(d), "")
        self.assertEqual((d / "f.txt").read_bytes(), b"seed\n")

    def test_a_merge_out_of_time_leaves_no_new_file_among_the_old_ones(self):
        """A merge stopped while it writes the checkout leaves git's own lock, which a person removes, and nothing else:
        the next pull then goes through."""
        d = self._clone("c21")
        new = self._slow_to_check_out(d)
        goes_on, half_way = Path(self.tmp.name) / "goes-on", Path(self.tmp.name) / "half-way"
        smudge = "if [ %%f = b.dat ]; then touch '%s'; while [ -e '%s' ] && [ ! -e '%s' ]; do sleep 0.05; done; fi; cat"
        self._run(["git", "config", "filter.slow.smudge", smudge % (half_way, half_way, goes_on)], d)
        before = self._head(d)
        for limit in longer_limits(1.5):

            def hurried(args, cwd, timeout=30, limit=limit):
                """The real git, whose merge writes one file of the three and stands still in the second."""
                return gitrun.git(args, cwd, timeout=limit if "merge" in args else timeout)

            self.assertEqual(pull(d, True, hurried), PullFailed("merge_timeout", before))
            self.assertEqual((self._head(d), self._changes(d)), (before, ""))
            if half_way.exists():
                break
            (d / ".git" / "index.lock").unlink(missing_ok=True)
        (d / ".git" / "index.lock").unlink()
        goes_on.touch()
        self.assertEqual(pull(d, True, gitrun.git), Pulled(before, new))

    def test_a_merge_stopped_after_it_moved_the_branch_keeps_its_files(self):
        """A merge that ran out of time after its commit was checked out is a pull that went through: nothing is put
        back, and the next pull finds nothing new."""
        d = self._clone("c19")
        after = self._push_change("c19b", "a/new.txt")

        def late(args, cwd, timeout=30):
            """The real git, whose merge does all its work and is then said to have run out of time."""
            answer = gitrun.git(args, cwd, timeout=timeout)
            return (None, "", "") if "merge" in args else answer

        self.assertEqual(pull(d, True, late).reason, "merge_timeout")
        self.assertEqual((self._head(d), self._changes(d)), (after, ""))
        self.assertTrue((d / "a" / "new.txt").is_file())
        self.assertEqual(pull(d, True, gitrun.git), UpToDate(after))

    def test_a_merge_a_close_has_little_time_left_for_ends_and_is_read_after_the_deadline(self):
        """A close's fetch took nearly all of its 30 seconds: the merge begun in the last moment is not stopped by the
        deadline, and HEAD is read after it although the deadline has passed."""
        d, clock = self._clone("c15"), FakeClock()
        new = self._slow_to_check_out(d)

        def running(args, cwd, timeout=30):
            """The real git on a clock that a fetch takes 29.7 seconds of, and a merge five."""
            answer = gitrun.git(args, cwd, timeout=timeout)
            clock.now += 29.7 if "fetch" in args else 5 if "merge" in args else 0
            return answer

        bounded = gitsync.Within(running, clock.now + 30, clock)
        self.assertEqual(pull(d, True, bounded), Pulled(self._head(self.root / "_seed"), new))
        self.assertEqual((self._head(d), self._changes(d)), (new, ""))

    def test_a_merge_a_close_has_no_time_left_for_is_not_begun(self):
        """With nothing left when the merge is due the checkout is not touched, and the next pull gets through."""
        d, clock = self._clone("c16"), FakeClock()
        old = self._head(d)
        new = self._push_change("c17")

        def running(args, cwd, timeout=30):
            """The real git on a clock on which reading the status takes all the time there is."""
            answer = gitrun.git(args, cwd, timeout=timeout)
            clock.now += 30 if "status" in args else 0
            return answer

        bounded = gitsync.Within(running, clock.now + 30, clock)
        self.assertEqual(pull(d, True, bounded), PullFailed("merge_timeout", old))
        self.assertEqual((self._head(d), self._changes(d)), (old, ""))
        self.assertEqual(pull(d, True, gitrun.git), Pulled(old, new))


class ScriptedGit:
    """A git runner answering each subcommand from a table, recording the calls (for answers a real repository
    cannot give on demand: a timeout, a failing status)."""

    def __init__(self, answers):
        """answers: {command after "-C <dir>": (rc, stdout, stderr)}; a command missing from it fails the test."""
        self.answers, self.calls = answers, []

    def __call__(self, args, cwd, timeout=None):
        """The scripted answer for the command after -C <dir>, whatever time it is given."""
        command = " ".join(args[2:])
        self.calls.append(command)
        return self.answers[command]


FETCH = "-c gc.auto=0 -c maintenance.auto=false fetch --quiet --no-recurse-submodules"
MERGE = (
    "-c branch.main.mergeOptions= -c merge.autoStash=false -c gc.autoDetach=false -c maintenance.autoDetach=false "
    "merge --ff-only --no-overwrite-ignore @{u}"
)
SCRIPT = {
    "rev-parse --show-toplevel": (0, "/repo\n", ""),
    "rev-parse HEAD": (0, A + "\n", ""),
    "rev-parse --git-path objects/pack": (0, ".git/objects/pack\n", ""),
    FETCH: (0, "", ""),
    "rev-parse --abbrev-ref @{u}": (0, "origin/main\n", ""),
    "rev-parse --git-path FETCH_HEAD": (0, ".git/FETCH_HEAD\n", ""),
    "status --porcelain --untracked-files=no --ignore-submodules=all": (0, "", ""),
    "rev-parse --symbolic-full-name HEAD": (0, "refs/heads/main\n", ""),
    "rev-parse --git-path HEAD.lock --git-path refs/heads/main.lock": (
        0,
        ".git/HEAD.lock\n.git/refs/heads/main.lock\n",
        "",
    ),
    "diff-tree -r -z --raw --no-renames --no-abbrev HEAD @{u}": (0, "", ""),
    MERGE: (0, "", ""),
}


class ScriptedPull(unittest.TestCase):
    """pull() for the git answers a temporary repository cannot produce on demand."""

    def test_fetch_timeout_stops_the_pull(self):
        """A fetch that did not finish (rc None) is error:fetch_timeout; no later step runs."""
        git = ScriptedGit(dict(SCRIPT, **{FETCH: (None, "", "")}))
        self.assertEqual(pull(Path("/repo"), False, git), PullFailed("fetch_timeout", A))
        self.assertEqual(
            git.calls,
            [
                "rev-parse --show-toplevel",
                "rev-parse HEAD",
                "rev-parse --git-path objects/pack",
                FETCH,
            ],
        )

    def test_status_failure_is_an_error_not_a_skip(self):
        """git status failing is error:status_failed; nothing is merged."""
        git = ScriptedGit(
            dict(SCRIPT, **{"status --porcelain --untracked-files=no --ignore-submodules=all": (128, "", "fatal")})
        )
        self.assertEqual(pull(Path("/repo"), False, git), PullFailed("status_failed", A))
        self.assertNotIn(MERGE, git.calls)

    def test_a_merge_that_ran_out_of_time_is_merge_timeout(self):
        """A merge that did not finish (rc None) is error:merge_timeout; git is asked for no other reason, only whether
        the merge had written anything."""
        git = ScriptedGit(dict(SCRIPT, **{MERGE: (None, "", "")}))
        self.assertEqual(pull(Path("/repo"), False, git), PullFailed("merge_timeout", A))
        status = "status --porcelain --untracked-files=no --ignore-submodules=all"
        self.assertEqual(git.calls[git.calls.index(MERGE) + 1 :], [status])

    def test_a_merge_whose_ancestry_check_fails_is_merge_failed(self):
        """When git cannot say whether HEAD is behind the upstream, the failed merge is error:merge_failed."""
        failed = {
            MERGE: (128, "", "fatal"),
            "merge-base --is-ancestor HEAD @{u}": (None, "", ""),
        }
        self.assertEqual(pull(Path("/repo"), False, ScriptedGit(dict(SCRIPT, **failed))), PullFailed("merge_failed", A))

    def test_missing_git_reads_as_not_git(self):
        """A git that cannot start (rc None everywhere) is skipped:not_git - the pull never raises."""
        self.assertEqual(pull(Path("/nowhere"), False, lambda args, cwd: (None, "", "")), PullSkipped("not_git", None))


class FakeClock:
    """A clock the test moves by hand."""

    def __init__(self, now=1000.0):
        """Start at `now` seconds."""
        self.now = now

    def __call__(self):
        """The current fake time."""
        return self.now


def repo_pull(share, several, run):
    """A build's pull record through held_checkout, leaving the held stretch at once."""
    with held_checkout(share, several, run) as record:
        return record


class SharedPull(unittest.TestCase):
    """held_checkout(): one pull per repository for several documents, every build for one."""

    def test_one_document_pulls_every_time_and_records_nothing(self):
        """Unshared: each call runs the pull; the share is untouched."""
        share, runs = PullShare(), []
        self.assertIs(share.clock, time.time)  # the clock that goes on while the computer sleeps
        run = lambda: runs.append(1) or UpToDate(A)  # noqa: E731
        self.assertEqual(repo_pull(share, False, run), repo_pull(share, False, run))
        self.assertEqual(len(runs), 2)
        self.assertIsNone(share.last)

    def test_several_documents_reuse_a_recent_pull(self):
        """Within the window the last outcome is reused with shared=True; after it, a new pull runs."""
        clock = FakeClock()
        share, runs = PullShare(clock), []
        run = lambda: runs.append(1) or Pulled(A, B)  # noqa: E731
        first = repo_pull(share, True, run)
        self.assertEqual(first, {"state": "ok", "reason": None, "head_before": A, "head_after": B})
        clock.now += gitsync.PULL_SHARE_S - 1
        self.assertEqual(repo_pull(share, True, run), dict(first, shared=True))
        clock.now += 1
        self.assertNotIn("shared", repo_pull(share, True, run))
        self.assertEqual(len(runs), 2)

    def test_a_requested_rebuild_shares_no_pull_that_began_before_it(self):
        """A pull made, or already running, when somebody asks for a rebuild does not stand for that rebuild's; the
        pull that rebuild makes is shared again."""
        share, runs = PullShare(FakeClock()), []
        run = lambda: runs.append(1) or UpToDate(A)  # noqa: E731
        repo_pull(share, True, run)
        share.ask()
        self.assertNotIn("shared", repo_pull(share, True, run))
        self.assertIs(repo_pull(share, True, run)["shared"], True)
        repo_pull(share, True, run)
        share.ask()
        repo_pull(share, True, lambda: share.ask() or run())  # somebody asks while this pull runs
        self.assertNotIn("shared", repo_pull(share, True, run))
        self.assertEqual(len(runs), 4)


class FakeDoc:
    """A document as the watch reads it: a state folder, a build lock, a build state, whether it builds from source and
    whether it is rebuildable (pulled for and rebuilt: built from source, or a figure document with a build command)."""

    def __init__(self, folder, builds_from_source=True, built=None, state="idle", command=False):
        """builds_from_source: False for a view-only PDF or a figure document; command: a figure document with a build
        command; built: head.txt's text, or None for no head.txt."""
        self.dir, self.builds_from_source = Path(folder), builds_from_source
        self.key = self.dir.name
        self.rebuildable = builds_from_source or command
        self.lock, self.bstate_lock = threading.Lock(), threading.Lock()
        self.bstate = {"state": state}
        self.dir.mkdir(parents=True, exist_ok=True)
        if built is not None:
            (self.dir / "head.txt").write_text(built, encoding="utf-8")


class Watch(unittest.TestCase):
    """SyncWatch: a round's pull, the builds it starts, its status, and the loop."""

    def setUp(self):
        """Two LaTeX documents (one built from an old commit) and a view-only PDF, in a temporary folder."""
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.ms = FakeDoc(root / "ms", built="aaaaaaa")
        self.hl = FakeDoc(root / "hl", built="bbbbbbb")
        self.pdf = FakeDoc(root / "pdf", builds_from_source=False)
        self.docs = [self.ms, self.hl, self.pdf]
        self.started = []
        self.last_failed = document_store.last_build_failed
        self.built_head = lambda doc: document_store.read_head(doc) or ""

    def tearDown(self):
        """Remove the folder."""
        self.tmp.cleanup()

    def once(self, watch, outcome, share=None, enabled=True):
        """One round with a pull that returns `outcome`, a fixed stamp; builds are recorded, not run."""
        return watch.once(
            self.docs,
            enabled,
            lambda: outcome,
            share or PullShare(),
            self.started.append,
            lambda: "T",
            self.built_head,
        )

    def test_disabled_without_git_pull(self):
        """Without --git-pull the status and a round are just "disabled"; nothing is pulled."""
        watch = SyncWatch()
        self.assertEqual(watch.status(self.docs, False, self.last_failed, self.built_head), {"state": "disabled"})
        self.assertEqual(watch.once(self.docs, False, None, PullShare(), None, None, None), {"state": "disabled"})

    def test_up_to_date_rebuilds_only_the_document_behind(self):
        """Nothing new upstream: only the LaTeX document built from another commit is rebuilt; the pull is shared."""
        watch, share = SyncWatch(), PullShare()
        out = self.once(watch, UpToDate(B), share)
        self.assertEqual(self.started, [self.ms])
        self.assertEqual(
            out, {"state": "updating", "reason": None, "head_before": B, "head_after": B, "checked_at": "T"}
        )
        self.assertEqual(share.fresh(), UpToDate(B))
        self.assertEqual(
            watch.status(self.docs, True, self.last_failed, self.built_head)["state"], "updating"
        )  # ms is still behind

    def test_fast_forward_rebuilds_every_latex_document(self):
        """After Pulled every LaTeX document is rebuilt, the view-only PDF never."""
        self.once(SyncWatch(), Pulled(A, B))
        self.assertEqual(self.started, [self.ms, self.hl])

    def test_one_pass_documents_rebuild_after_pull(self):
        """An iterable consumed while claiming locks still supplies documents for rebuild decisions."""
        watch = SyncWatch()
        out = watch.once(
            iter(self.docs),
            True,
            lambda: Pulled(A, B),
            PullShare(),
            self.started.append,
            lambda: "T",
            self.built_head,
        )
        self.assertEqual(self.started, [self.ms, self.hl])
        self.assertEqual(out["state"], "updating")

    def test_refusal_is_recorded_and_builds_nothing(self):
        """A refused pull replaces the status with blocked/error and its reason."""
        watch = SyncWatch()
        out = self.once(watch, PullFailed("fetch_failed", A))
        self.assertEqual(self.started, [])
        self.assertEqual(watch.status(self.docs, True, self.last_failed, self.built_head), out)
        self.assertEqual((out["state"], out["reason"]), ("error", "fetch_failed"))

    def test_a_running_build_defers_the_round_and_keeps_the_heads(self):
        """A held build lock defers without pulling; the previous heads stay in the status; every lock is released."""
        watch = SyncWatch()
        self.once(watch, PullSkipped("dirty", A))
        self.hl.lock.acquire()
        try:
            out = self.once(watch, None)
        finally:
            self.hl.lock.release()
        self.assertEqual(out, {"state": "deferred", "reason": "building", "checked_at": "T"})
        self.assertEqual(watch.status(self.docs, True, self.last_failed, self.built_head)["head_after"], A)
        self.assertFalse(self.ms.lock.locked())

    def test_status_settles_when_every_document_reached_the_commit(self):
        """ "updating" becomes "current" once each LaTeX document's head.txt names the pulled commit."""
        watch = SyncWatch()
        self.once(watch, UpToDate(B))
        (self.ms.dir / "head.txt").write_text("bbbbbbb", encoding="utf-8")
        self.assertEqual(
            (watch.status(self.docs, True, self.last_failed, self.built_head)["state"], watch.record["state"]),
            ("current", "current"),
        )

    def test_status_reports_a_failed_build(self):
        """A document still behind whose build failed turns the status to error/build_failed."""
        watch = SyncWatch()
        self.once(watch, UpToDate(B))
        self.ms.bstate["state"] = "fail"
        status = watch.status(self.docs, True, self.last_failed, self.built_head)
        self.assertEqual((status["state"], status["reason"]), ("error", "build_failed"))

    def test_watch_survives_a_crashing_round(self):
        """A round that raises is printed and recorded as error/unexpected; the loop stops when told."""
        watch, stop = SyncWatch(), threading.Event()

        def crash():
            """Stop after this round, then fail."""
            stop.set()
            raise RuntimeError("boom")

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            watch.watch(stop, 60, crash, lambda: "T")
        self.assertIn("RuntimeError: boom", err.getvalue())
        self.assertEqual(
            watch.record,
            {"state": "error", "reason": "unexpected", "checked_at": "T", "head_before": None, "head_after": None},
        )

    def test_deferred_round_retries_soon(self):
        """A deferred round waits min(DEFERRED_RETRY_S, every) before the next, not the full interval."""
        watch, stop, rounds = SyncWatch(), threading.Event(), []

        def deferred_then_stop():
            """Deferred first, then stop the loop."""
            rounds.append(1)
            if len(rounds) == 2:
                stop.set()
            return {"state": "deferred"}

        watch.watch(stop, 0.05, deferred_then_stop, lambda: "T")
        self.assertEqual(len(rounds), 2)


class WatchFigureCommand(unittest.TestCase):
    """A figure document with a build command (docs/adr/0059-figure-document-builds.md D4): a round that pulled or found
    nothing new rebuilds it when its command is due (self.due), never after a refusal, and holds its build lock during
    the pull like a LaTeX document's; a figure document without a command is never pulled for."""

    def setUp(self):
        """A LaTeX document, fig (a figure document with a command, published from an old commit) and plain (a figure
        document with no command), in a temporary folder."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.ms = FakeDoc(root / "ms", built="aaaaaaa")
        self.fig = FakeDoc(root / "fig", builds_from_source=False, built="aaaaaaa", command=True)
        self.plain = FakeDoc(root / "plain", builds_from_source=False, built="aaaaaaa")
        self.docs = [self.ms, self.fig, self.plain]
        self.started = []
        self.last_failed = document_store.last_build_failed
        self.built_head = lambda doc: document_store.read_head(doc) or ""
        self.due = {self.fig}  # the figure documents whose command is due

    def once(self, watch, outcome):
        """One round with a pull that returns `outcome` (or runs it, when it is callable); builds are recorded, and a
        figure document's command is due when it is in self.due."""
        run = outcome if callable(outcome) else lambda: outcome
        return watch.once(
            self.docs,
            True,
            run,
            PullShare(),
            self.started.append,
            lambda: "T",
            self.built_head,
            command_due=lambda doc: doc in self.due,
            last_failed=self.last_failed,
        )

    def test_rounds_after_a_command_failed_for_the_commit_keep_reporting_the_failure(self):
        """fig's command failed for the commit checked out (its pages still stand for an older one, its last build
        failed) and is not due again: round after round that finds nothing new reports ("error", build_failed), as the
        updating status settled, instead of "current"; GET /api/meta's status says the same. Once fig is built from
        the commit, the next round is current."""
        (self.ms.dir / "head.txt").write_text(B[:7], encoding="utf-8")
        self.fig.bstate["state"] = "fail"
        self.due.clear()
        watch = SyncWatch()
        for _ in range(2):
            out = self.once(watch, UpToDate(B))
            self.assertEqual((self.started, out["state"], out["reason"]), ([], "error", "build_failed"))
            status = watch.status(self.docs, True, self.last_failed, self.built_head)
            self.assertEqual((status["state"], status["reason"]), ("error", "build_failed"))
        (self.fig.dir / "head.txt").write_text(B[:7], encoding="utf-8")
        self.fig.bstate["state"] = "ok"
        self.assertEqual(self.once(watch, UpToDate(B))["state"], "current")

    def test_a_round_that_kept_a_build_failure_still_counts_as_pulled_for_a_close(self):
        """A close settles its figure command after a round that fast-forwarded or found nothing new - including one
        that kept reporting a build failure - and never after a refused or deferred round (gitsync.round_pulled)."""
        for out, want in (
            ({"state": "updated"}, True),
            ({"state": "updating"}, True),
            ({"state": "current", "reason": None}, True),
            ({"state": "error", "reason": "build_failed"}, True),
            ({"state": "error", "reason": "fetch_failed"}, False),
            ({"state": "blocked", "reason": "dirty"}, False),
            ({"state": "deferred", "reason": "building"}, False),
        ):
            with self.subTest(out=out):
                self.assertIs(gitsync.round_pulled(out), want)

    def test_a_pull_that_moved_head_runs_the_due_command(self):
        """After Pulled the LaTeX document and fig are rebuilt; plain is not, and the round reports updating."""
        out = self.once(SyncWatch(), Pulled(A, B))
        self.assertEqual(self.started, [self.ms, self.fig])
        self.assertEqual(out["state"], "updating")

    def test_an_up_to_date_pull_runs_a_command_that_is_still_due(self):
        """UpToDate with fig's command due (a LaTeX rebuild's pull moved HEAD before the round, or a close came before
        the round that fast-forwarded started it) starts fig's build; with the command not due - it already ran for
        this commit, even if it failed - nothing starts. (The LaTeX document, published from an older commit, is
        rebuilt either way.)"""
        out = self.once(SyncWatch(), UpToDate(B))
        self.assertEqual((self.started, out["state"]), ([self.ms, self.fig], "updating"))
        self.started.clear()
        self.due.clear()
        self.once(SyncWatch(), UpToDate(B))
        self.assertEqual(self.started, [self.ms])

    def test_a_refusal_never_runs_the_command(self):
        """PullSkipped and PullFailed start no build of fig, due or not."""
        for outcome in (PullSkipped("dirty", A), PullFailed("fetch_failed", A)):
            with self.subTest(outcome=type(outcome).__name__):
                self.started.clear()
                self.once(SyncWatch(), outcome)
                self.assertNotIn(self.fig, self.started)

    def test_the_pull_holds_the_figure_documents_lock_and_a_running_command_defers_the_round(self):
        """During the pull fig's build lock is held (a fast-forward never lands while its command reads the checkout),
        plain's is not; while fig is building, the round is deferred without pulling."""
        held = []

        def pull():
            """Record which locks are held while the pull runs."""
            held.append((self.fig.lock.locked(), self.plain.lock.locked()))
            return Pulled(A, B)

        watch = SyncWatch()
        self.once(watch, pull)
        self.assertEqual(held, [(True, False)])
        self.assertFalse(self.fig.lock.locked())
        with self.fig.lock:
            out = self.once(watch, None)
        self.assertEqual((out["state"], out["reason"]), ("deferred", "building"))

    def test_status_settles_once_the_command_published_the_pulled_commit(self):
        """ "updating" stays while fig's head.txt names the old commit and turns "current" once both rebuildable documents
        name the pulled one; a failed command build behind it reports error/build_failed."""
        watch = SyncWatch()
        self.once(watch, Pulled(A, B))
        (self.ms.dir / "head.txt").write_text("bbbbbbb", encoding="utf-8")
        self.fig.bstate["state"] = "fail"
        status = watch.status(self.docs, True, self.last_failed, self.built_head)
        self.assertEqual((status["state"], status["reason"]), ("error", "build_failed"))
        watch = SyncWatch()
        self.fig.bstate["state"] = "ok"
        self.once(watch, Pulled(A, B))
        self.assertEqual(watch.status(self.docs, True, self.last_failed, self.built_head)["state"], "updating")
        (self.fig.dir / "head.txt").write_text("bbbbbbb", encoding="utf-8")
        self.assertEqual(watch.status(self.docs, True, self.last_failed, self.built_head)["state"], "current")


# ---------------------------------------------------------------- through server.py's wiring
#
# --git-pull inside a build, and the remote-main watch as the server wires it. These classes load server.py
# (helpers.ps) and drive the module through its bindings; the tests above call the module on its own.

# ---------------------------------------------------------------- --git-pull (docs/handbook/build-sync.md §재빌드 전 원격 main 당겨오기 (`--git-pull`))

# The pull against real repositories (every outcome, main-only, a subfolder, no shell) is src/limn/sync/tests/test_gitsync.py.


class GitPullBuildIntegration(Base):
    """The server preserves pull outcomes in completed build records and stale-build metadata."""

    @needs_tex("latexmk", "pdftoppm")
    def test_pull_result_surfaces_in_build_response_and_state(self):
        """A non-repository pull refusal appears in the build result and persisted build state with the same head."""
        set_config(git_pull=True)
        res = ps.APP.build_requests.build_all(ps.APP.docs[0])
        self.assertIsInstance(res, BuildOk)
        # the temporary manuscript from Base.setUp() isn't a git repo — verify not_git actually triggers.
        self.assertEqual(res.pull, {"state": "skipped", "reason": "not_git", "head_before": None, "head_after": None})
        self.assertEqual(res.head, ps.APP.C.state.joinpath("head.txt").read_text().strip())
        snap = document_store.state_snapshot(ps.APP.docs[0])
        self.assertEqual(snap.get("pull"), res.pull)
        self.assertEqual(snap.get("head"), res.head)

    @needs_tex("latexmk", "pdftoppm")
    def test_pull_absent_when_flag_off(self):
        """A build without --git-pull carries no pull record even when LaTeX succeeds."""
        set_config(git_pull=False)
        res = ps.APP.build_requests.build_all(ps.APP.docs[0])
        self.assertIsInstance(res, BuildOk)
        self.assertIsNone(res.pull)

    @needs_tex("latexmk", "pdftoppm")
    def test_pull_bumped_mtime_does_not_falsely_mark_stale(self):
        """A fast-forward's new source mtime becomes the build baseline, leaving a fresh PDF unmarked."""
        # bug: BuildRequests.tracked() used to commit the pre-pull value (src_mtime_at_start) as built_src_mtime,
        # so when pull pushed the .tex mtime forward (as a real fast-forward merge does), the "manuscript
        # modified" badge kept showing even though the build had just finished with that new manuscript.
        # The measurement must happen after pull (before copy).
        set_config(git_pull=True)

        @contextlib.contextmanager
        def fake_pull():
            """Advance the source mtime like a fast-forward before giving its commit range."""
            # simulate a git fast-forward — pushes the .tex mtime forward like a real merge would.
            os.utime(self.main, (time.time() + 50, time.time() + 50))
            yield {"state": "ok", "head_before": "aaa1111", "head_after": "bbb2222"}

        with mock.patch.object(ps.APP.sync_service, "checkout", side_effect=fake_pull):
            res = ps.APP.build_requests.build_all(ps.APP.docs[0])
        self.assertIsInstance(res, BuildOk)
        ps.APP.docs[0].mcache[2] = 0.0
        m = ps.APP.document_views.meta(ps.APP.docs[0], dict(LOCAL_ACTOR), light=True)
        self.assertIs(m["stale_build"], False)
        self.assertAlmostEqual(
            document_store.read_built_src_mtime(ps.APP.docs[0]),
            source_mtime_store.src_mtime(ps.APP.docs[0], ps.APP.C.state, force=True),
            delta=1.0,
        )

    @needs_tex("latexmk", "pdftoppm")
    def test_edit_after_copy_phase_still_marks_stale(self):
        """An edit made after source copy leaves the newly compiled PDF marked stale."""
        # even when using the post-pull mtime (or the copy-start time when there's no pull), editing the
        # source after copy (while latex is compiling) means that edit wasn't part of this build, so the
        # "manuscript modified" badge must still show.
        set_config(git_pull=True)
        original_run_logged = run_logged

        def bump_then_run(cmd, cwd, timeout, **how):
            """Edit the source at the compile boundary, then run the real command."""
            # edit the source after copy finishes (during the latex phase): a new time alone is no edit
            self.main.write_text(self.main.read_text(encoding="utf-8") + "% edited\n", encoding="utf-8")
            os.utime(self.main, (time.time() + 50, time.time() + 50))
            return original_run_logged(cmd, cwd, timeout, **how)

        @contextlib.contextmanager
        def fake_pull():
            """Keep HEAD unchanged so the test isolates edits after the copy phase."""
            yield {"state": "up_to_date", "head_before": "aaa1111", "head_after": "aaa1111"}

        with (
            mock.patch.object(ps.APP.sync_service, "checkout", side_effect=fake_pull),
            mock.patch.object(latex_build, "run_logged", side_effect=bump_then_run),
        ):
            res = ps.APP.build_requests.build_all(ps.APP.docs[0])
        self.assertIsInstance(res, BuildOk)
        ps.APP.docs[0].mcache[2] = 0.0
        m = ps.APP.document_views.meta(ps.APP.docs[0], dict(LOCAL_ACTOR), light=True)
        self.assertIs(m["stale_build"], True)


class UpstreamCheckout(Base):
    """The manuscript as a clean main checkout tracking a local bare origin, with a second clone that publishes upstream
    changes; --git-pull on."""

    def setUp(self):
        """Track local main from the manuscript, with a second clone for upstream changes."""
        super().setUp()
        self.origin = Path(self.tmp.name) / "origin.git"
        self.upstream = Path(self.tmp.name) / "upstream"
        self._git(self.src, "init", "--quiet", "-b", "main")
        self._git(self.src, "config", "user.email", "alice@example.com")
        self._git(self.src, "config", "user.name", "Alice")
        self._git(self.src, "add", "main.tex")
        self._git(self.src, "commit", "--quiet", "-m", "Initial manuscript")
        self._git(self.src, "clone", "--quiet", "--bare", str(self.src), str(self.origin))
        self._git(self.src, "remote", "add", "origin", str(self.origin))
        self._git(self.src, "push", "--quiet", "-u", "origin", "main")
        self._git(self.src, "clone", "--quiet", str(self.origin), str(self.upstream))
        self._git(self.upstream, "config", "user.email", "alice@example.com")
        self._git(self.upstream, "config", "user.name", "Alice")
        set_config(git_pull=True)

    def _git(self, cwd, *args):
        """Run fixture Git commands without involving a network or external manuscript."""
        result = gitrun.run_git(args, cwd, 10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def _advance_upstream(self):
        """Publish a new manuscript commit while leaving the server checkout behind."""
        (self.upstream / "main.tex").write_text(self.main.read_text() + "\n% Upstream change\n", encoding="utf-8")
        self._git(self.upstream, "add", "main.tex")
        self._git(self.upstream, "commit", "--quiet", "-m", "Update manuscript")
        self._git(self.upstream, "push", "--quiet")
        return self._git(self.upstream, "rev-parse", "HEAD")

    @contextlib.contextmanager
    def _held_compiler(self):
        """Keep real workers running at the external compiler boundary, then await lock cleanup."""
        release = threading.Event()

        def compile_failure(cmd, cwd, timeout, env=None, **_how):
            """Return a deterministic compiler failure once running state has been observed."""
            if not release.wait(10):
                raise TimeoutError("test did not release compiler")
            return 1, "controlled compiler failure", False

        with mock.patch.object(latex_build, "run_logged", side_effect=compile_failure):
            try:
                yield
            finally:
                release.set()
                for doc in ps.APP.docs:
                    acquired = doc.lock.acquire(timeout=10)
                    if acquired:
                        doc.lock.release()
                    self.assertTrue(acquired, "build worker did not release its document")


class AutomaticMainSync(UpstreamCheckout):
    """The server watch pulls a real local upstream and persists actual scheduled builds."""

    def test_new_head_schedules_each_tex_document_once(self):
        """A real fast-forward schedules one persisted build per LaTeX document and none for the PDF."""
        docs = [
            Doc("ms", "Body", src=self.src, main=self.main, paths=ps.APP.C.paths),
            Doc("hl", "Highlights", src=self.src, main=self.main, paths=ps.APP.C.paths),
            Doc("pdf", "Reference", kind="pdf", src=self.src, main=self.src / "ref.pdf", paths=ps.APP.C.paths),
        ]
        ps.APP.set_docs(docs)
        head = self._advance_upstream()
        with self._held_compiler():
            out = ps.APP.sync_service.once()
            self.assertEqual(out["state"], "updating")
            self.assertEqual(self._git(self.src, "rev-parse", "HEAD"), head)
            self.assertEqual(self.main.read_text(), (self.upstream / "main.tex").read_text())
            self.assertEqual([document_store.state_snapshot(d)["state"] for d in docs], ["running", "running", "idle"])
        self.assertEqual([build_history_store.load_builds(d)["seq"] for d in docs], [1, 1, 0])
        for doc in docs[:2]:
            self.assertEqual(build_history_store.load_builds(doc)["last"]["state"], "fail")
            self.assertEqual((doc.dir / "build.log").read_text(), "controlled compiler failure")
        self.assertFalse((docs[2].dir / "builds.json").exists())

    def test_current_head_still_rebuilds_old_pdf_on_startup(self):
        """A current checkout with an older built HEAD produces a new persisted build on startup."""
        doc = ps.APP.docs[0]
        (doc.dir / "head.txt").write_text("aaaaaaa", encoding="utf-8")
        head = self._git(self.src, "rev-parse", "HEAD")
        with self._held_compiler():
            out = ps.APP.sync_service.once()
            self.assertEqual(out["state"], "updating")
            self.assertEqual(document_store.state_snapshot(doc)["state"], "running")
            self.assertEqual(self._git(self.src, "rev-parse", "HEAD"), head)
        self.assertEqual(build_history_store.load_builds(doc)["seq"], 1)
        self.assertEqual(build_history_store.load_builds(doc)["last"]["state"], "fail")

    def test_dirty_checkout_is_visible_and_never_rebuilt(self):
        """A dirty checkout stays untouched, reports its refusal in meta, and creates no build history."""
        head = self._git(self.src, "rev-parse", "HEAD")
        self._advance_upstream()
        content = self.main.read_text() + "\n% Uncommitted local change\n"
        self.main.write_text(content, encoding="utf-8")
        with self._held_compiler():
            out = ps.APP.sync_service.once()
            self.assertEqual(out["state"], "blocked")
            self.assertEqual(document_store.state_snapshot(ps.APP.docs[0])["state"], "idle")
        self.assertEqual(self._git(self.src, "rev-parse", "HEAD"), head)
        self.assertEqual(self.main.read_text(), content)
        self.assertEqual(build_history_store.load_builds(ps.APP.docs[0])["seq"], 0)
        self.assertFalse((ps.APP.docs[0].dir / "builds.json").exists())
        self.assertEqual(
            ps.APP.document_views.meta(ps.APP.docs[0], dict(LOCAL_ACTOR), light=True)["sync"]["reason"], "dirty"
        )

    def test_topic_branch_is_not_pulled_or_rebuilt(self):
        """The watch's main-only policy leaves a clean topic branch and its build history untouched."""
        self._git(self.src, "checkout", "--quiet", "-b", "topic")
        self._git(self.src, "branch", "--set-upstream-to=origin/main", "topic")
        head = self._git(self.src, "rev-parse", "HEAD")
        self._advance_upstream()
        with self._held_compiler():
            out = ps.APP.sync_service.once()
            self.assertEqual((out["state"], out["reason"]), ("blocked", "not_main"))
            self.assertEqual(document_store.state_snapshot(ps.APP.docs[0])["state"], "idle")
        self.assertEqual(self._git(self.src, "rev-parse", "HEAD"), head)
        self.assertEqual(build_history_store.load_builds(ps.APP.docs[0])["seq"], 0)

    def test_updating_clears_when_pdf_reaches_synced_head(self):
        """An "updating" status turns "current" once the PDF was built from the pulled commit."""
        set_config(git_pull=True)
        with ps.APP.RT.sync_watch.lock:
            ps.APP.RT.sync_watch.record.update(state="updating", reason=None, head_after="b" * 40)
        (ps.APP.C.state / "head.txt").write_text("bbbbbbb", encoding="utf-8")
        self.assertEqual(ps.APP.sync_service.status()["state"], "current")

    def test_failed_pdf_build_reports_error(self):
        """An "updating" status turns error/build_failed when a document still behind the commit failed its build."""
        set_config(git_pull=True)
        with ps.APP.RT.sync_watch.lock:
            ps.APP.RT.sync_watch.record.update(state="updating", reason=None, head_after="b" * 40)
        (ps.APP.C.state / "head.txt").write_text("aaaaaaa", encoding="utf-8")
        with ps.APP.docs[0].bstate_lock:
            ps.APP.docs[0].bstate["state"] = "fail"
        status = ps.APP.sync_service.status()
        self.assertEqual((status["state"], status["reason"]), ("error", "build_failed"))


if __name__ == "__main__":
    unittest.main()


class AskedLock:
    """A lock that sets `asked` whenever a thread asks for it, then behaves as the lock it wraps (test double for
    PullShare.lock, to know a competing pull has reached it)."""

    def __init__(self, lock, asked):
        """Wrap lock; asked is set on every acquire."""
        self.lock, self.asked = lock, asked

    def acquire(self, blocking=True, timeout=-1):
        """Note the request, then take the wrapped lock."""
        self.asked.set()
        return self.lock.acquire(blocking, timeout)

    def release(self):
        """Give the wrapped lock back."""
        self.lock.release()

    def locked(self):
        """Whether the wrapped lock is held."""
        return self.lock.locked()

    def __enter__(self):
        """Take the lock, as `with lock:` does."""
        self.acquire()
        return self

    def __exit__(self, *exc):
        """Give the lock back."""
        self.release()


class PullDuringAnotherBuild(UpstreamCheckout):
    """A manual rebuild of one document pulls while another document builds (docs/handbook/build-sync.md §여러 문서에서의
    pull): the building document's pages must name the commit they were copied from, never one pulled after."""

    def _two_documents(self):
        """Two LaTeX documents over the one manuscript, both rebuilt under --git-pull."""
        docs = [
            Doc("ms", "Body", src=self.src, main=self.main, paths=ps.APP.C.paths),
            Doc("hl", "Highlights", src=self.src, main=self.main, paths=ps.APP.C.paths),
        ]
        ps.APP.set_docs(docs)
        return docs

    def _pass_the_shared_window(self):
        """Let the last pull be as old as a shared pull may get (PULL_SHARE_S), without the wait."""
        ps.APP.RT.pull_share.at -= gitsync.PULL_SHARE_S

    def _other_rebuild_pulls(self, upstream_moved: bool = False, starting: threading.Event | None = None):
        """Another document's rebuild pulling past the shared window (PULL_SHARE_S): upstream moved meanwhile (moved
        here unless upstream_moved says it already was). starting is set just before the pull asks for the checkout."""
        if not upstream_moved:
            self._advance_upstream()
        self._pass_the_shared_window()
        if starting is not None:
            starting.set()
        with ps.APP.sync_service.checkout() as record:
            return record

    def _rebuild_after_the_clock_moved(self, seconds):
        """A document's rebuild pulls; the system's clock then moves by seconds, while the process hardly runs, and a
        commit is pushed. Returns that commit and the `pull` record of another document's rebuild."""
        self._two_documents()
        clock = ps.APP.RT.pull_share.clock = FakeClock()
        with ps.APP.sync_service.checkout() as record:
            self.assertEqual(record["state"], "up_to_date")
        head = self._advance_upstream()
        clock.now += seconds
        with ps.APP.sync_service.checkout() as record:
            return head, record

    def test_a_pull_made_before_the_computer_slept_is_not_shared_after_it_wakes(self):
        """The computer sleeps for an hour right after a rebuild's pull. The next rebuild pulls the commits pushed
        meanwhile instead of building the checkout from before the sleep."""
        head, record = self._rebuild_after_the_clock_moved(3600)
        self.assertEqual((record["state"], record["head_after"], "shared" in record), ("ok", head, False))

    def test_a_system_clock_set_back_does_not_keep_an_old_pull_shared(self):
        """The clock is set back an hour after a rebuild's pull: the next rebuild pulls the commits pushed since
        instead of reusing that pull until the clock has caught up."""
        head, record = self._rebuild_after_the_clock_moved(-3600)
        self.assertEqual((record["state"], record["head_after"], "shared" in record), ("ok", head, False))

    def test_a_rebuild_asked_for_right_after_a_push_builds_the_pushed_commit(self):
        """An agent pushes seconds after another build pulled, then asks for a rebuild and waits for it: the rebuild
        pulls the pushed commit, and does not report the pages of the commit before it as built."""
        docs, requests = self._two_documents(), ps.APP.build_requests
        with ps.APP.sync_service.checkout() as record:
            self.assertEqual(record["state"], "up_to_date")
        head = self._advance_upstream()
        with mock.patch.object(latex_build, "run_logged", return_value=(1, "controlled failure", False)):
            result = requests.rebuild(docs[0], post_authority(requests, dict(LOCAL_ACTOR), "rebuild", docs[0]))
        self.assertEqual((result.pull["state"], result.pull["head_after"]), ("ok", head))
        self.assertEqual(self._git(self.src, "rev-parse", "HEAD"), head)

    def test_the_watch_not_pulling_a_branch_does_not_keep_a_rebuild_from_pulling_it(self):
        """The watch leaves a checkout that is not on main alone; a rebuild pulls whatever branch is checked out. A
        rebuild right after a round of the watch pulls the branch and does not reuse the round's refusal."""
        self._two_documents()
        for clone in (self.src, self.upstream):
            self._git(clone, "checkout", "--quiet", "-b", "topic")
        self._git(self.src, "push", "--quiet", "-u", "origin", "topic")
        self._git(self.upstream, "fetch", "--quiet")
        self._git(self.upstream, "branch", "--quiet", "-u", "origin/topic")
        head = self._advance_upstream()
        self.assertEqual(ps.APP.sync_service.once()["reason"], "not_main")
        with ps.APP.sync_service.checkout() as record:
            self.assertEqual((record["state"], record["head_after"]), ("ok", head))

    @needs_tex("latexmk", "pdftoppm")
    def test_a_pull_during_latexmk_leaves_the_built_commit_in_head_txt(self):
        """Document A copies commit X; while its latexmk runs, B's rebuild fast-forwards to Y. A's head.txt names X,
        so the next watch round still finds A behind Y and rebuilds it."""
        built, _ = self._two_documents()
        before = self._git(self.src, "rev-parse", "--short", "HEAD")
        original = run_logged
        pulled = []

        def pull_then_compile(cmd, cwd, timeout, **how):
            """B's rebuild pulls once, as A's latexmk starts on the copy of X."""
            if not pulled:
                pulled.append(self._other_rebuild_pulls())
            return original(cmd, cwd, timeout, **how)

        with mock.patch.object(latex_build, "run_logged", side_effect=pull_then_compile):
            res = ps.APP.build_requests.build_all(built)
        self.assertIsInstance(res, BuildOk)
        self.assertEqual(pulled[0]["state"], "ok")
        self.assertNotEqual(self._git(self.src, "rev-parse", "--short", "HEAD"), before)
        self.assertEqual((built.dir / "head.txt").read_text().strip(), before)
        self.assertEqual(res.head, before)

    @needs_tex("latexmk", "pdftoppm")
    def test_another_documents_pull_waits_while_a_document_copies(self):
        """Document A copies the checkout while B's rebuild pulls past the shared window: B's fast-forward waits until
        A's copy is made, so A compiles and names one commit."""
        built, _ = self._two_documents()
        before = self._git(self.src, "rev-parse", "--short", "HEAD")
        original = manuscript_copy_service.copy_manuscript
        pulls: list = []
        racer: list[threading.Thread] = []

        def copy_while_another_pulls(src, dest, state, keep=(), *, sealed=False):
            """A holds the shared lock as it copies. With upstream already moved, start B's pull and wait until B asks
            for that lock; B is still waiting for it a second later and HEAD has not moved. Then make A's copy."""
            share = ps.APP.RT.pull_share
            self.assertTrue(share.lock.locked(), "A copies without holding the shared pull lock")
            self._advance_upstream()
            asked = threading.Event()
            share.lock = AskedLock(share.lock, asked)
            racer.append(threading.Thread(target=lambda: pulls.append(self._other_rebuild_pulls(True)), daemon=True))
            racer[0].start()
            self.assertTrue(asked.wait(10), "B's pull never asked for the shared lock")
            racer[0].join(1.0)
            self.assertTrue(racer[0].is_alive(), "B's pull did not wait for A's copy")
            self.assertEqual(self._git(self.src, "rev-parse", "--short", "HEAD"), before)
            original(src, dest, state, keep, sealed=sealed)

        lock = ps.APP.RT.pull_share.lock
        try:
            with mock.patch.object(latex_build, "copy_manuscript", side_effect=copy_while_another_pulls):
                res = ps.APP.build_requests.build_all(built)
            racer[0].join(10)
        finally:
            ps.APP.RT.pull_share.lock = lock
        self.assertIsInstance(res, BuildOk)
        self.assertEqual(pulls[0]["state"], "ok")
        self.assertEqual((built.dir / "head.txt").read_text().strip(), before)
        self.assertNotIn("Upstream change", (built.build / "main.tex").read_text())
