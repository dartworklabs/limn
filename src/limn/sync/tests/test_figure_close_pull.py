"""The pull a figure pin's close runs (docs/handbook/api.md §닫을 때 사유 남기기): when an agent closes a pin of a
watched document with a close reference, the merged change is fast-forwarded and imported before the close is written
and its notice emitted, so the person who gets "처리됨" already sees the edited figure.

RefreshWatched drives the sync service's refresh_watched with a recording git runner and refresh hook; the classes
after it go through server.py's wiring and the HTTP handler against a real checkout with an upstream
(helpers_figure.FigureRepo), with Poppler stood in for (helpers_figure.fake_poppler).

Run: uv run pytest -q src/limn/sync/tests/test_figure_close_pull.py
"""

import contextlib
import dataclasses
import io
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from limn.builds import figure
from limn.builds.document_store import cur_pages, state_snapshot
from limn.builds.values import BuildAborted, BuildOk, BuildStarted
from limn.runtime.documents import Doc, RunPaths
from limn.security.access import LOCAL_ACTOR
from limn.sync.rules import Pulled
from limn.sync.run import PullShare, SyncWatch, settle_command
from limn.sync.service import SyncContext, SyncService

from helpers import add_pin, minimal_pdf, ps, pulled, set_config
from helpers_access import ALICE, ALICE_ACTOR, AccessBase
from helpers_authority import post_authority
from helpers_figure import FIGURE_SPEC, FigureRepo, fake_poppler, make_figure_set_docs
from helpers_time import least_seconds


class RefreshWatched(unittest.TestCase):
    """SyncService.refresh_watched: one watch round (the pull), then the refresh of the named document, in that order."""

    def setUp(self):
        """A figure document and a LaTeX document over a temporary folder, and a log of git calls and refreshes."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        paths = RunPaths(root, root / "main.tex", root / "state")
        self.fig = Doc("fig", "그림", "figure", root / "figs", root / "figs" / "f.limnmap.json", paths=paths)
        self.ms = Doc("ms", "본문", "tex", root, root / "main.tex", paths=paths)
        self.log = []

    def service(
        self,
        enabled=True,
        budget=30.0,
        git=None,
        build_timeout=0.0,
        start_build=None,
        command_due=None,
        publication=None,
        ticks=time.monotonic,
    ):
        """A sync service over the two documents with a refresh budget of `budget` seconds, counted on the clock `ticks`,
        and a build timeout of `build_timeout`. Its git (by default one that answers 'not a repository'), its build
        starter (by default one that logs) and its refresh log each call; the refresh logs the wait it was given and
        answers `publication`. command_due says whether fig's build command is due (by default never)."""

        def not_git(args, cwd, timeout=30.0):
            """Log the git subcommand and answer as outside a repository."""
            self.log.append(("git", args[2] if args[0] == "-C" else args[0]))
            return 128, "", "not a git repository"

        def refresh(doc, wait):
            """Log the refresh and answer as told."""
            self.log.append(("refresh", doc.key, wait))
            return publication

        self.share, watch = PullShare(), SyncWatch()
        return SyncService(
            lambda: SyncContext(
                manuscript=Path("/srv/paper"),
                enabled=enabled,
                docs=[self.ms, self.fig],
                share=self.share,
                watch=watch,
                start_build=start_build or (lambda doc: self.log.append(("build", doc.key))),
                last_failed=lambda doc: False,
                built_head=lambda doc: "",
                refresh_now=refresh,
                git=git or not_git,
                git_until=lambda stop, args, cwd, timeout, silence: None,
                writing=contextlib.nullcontext,
                refresh_budget=budget,
                ticks=ticks,
                build_timeout=build_timeout,
                command_due=command_due or (lambda doc: False),
            )
        )

    def up_to_date_git(self, args, cwd, timeout=30.0):
        """A repository on main tracking origin/main whose fetch brings nothing new: the pull ends UpToDate."""
        self.log.append(("git", args[2] if args[0] == "-C" else args[0]))
        answers = {"--show-toplevel": "/srv/paper", "--abbrev-ref": "origin/main"}
        answers["for-each-ref"] = "* origin refs/heads/main"
        for key, answer in answers.items():
            if key in args:
                return 0, answer, ""
        if "status" in args:
            return 0, "", ""
        return 0, "a" * 40, ""

    def test_a_build_that_breaks_inside_its_checkout_still_starts_the_due_command(self):
        """A LaTeX build's pull that found the checkout up to date leaves fig's command due; when the build then fails
        unexpectedly while it still holds the checkout (its copy raised), the command starts anyway, after the block,
        and the build's exception still reaches the caller."""
        self.fig.build_command = Path("figs/build.sh")
        service = self.service(git=self.up_to_date_git, command_due=lambda doc: doc is self.fig)
        with self.assertRaises(RuntimeError), service.checkout() as record:
            self.assertEqual(record["state"], "up_to_date")
            raise RuntimeError("copy broke")
        self.assertIn(("build", "fig"), self.log)

    def test_a_due_command_that_cannot_start_does_not_hide_the_builds_failure(self):
        """The build breaks inside its checkout and starting fig's due command breaks too: the build's own exception is
        the one raised, and the second failure is only warned."""
        self.fig.build_command = Path("figs/build.sh")

        def cannot_start(doc):
            """Starting a build fails, as a thread that cannot be created does."""
            raise RuntimeError("can't start new thread")

        service = self.service(
            git=self.up_to_date_git, start_build=cannot_start, command_due=lambda doc: doc is self.fig
        )
        with (
            mock.patch("sys.stderr") as stderr,
            self.assertRaisesRegex(OSError, "copy broke"),
            service.checkout(),
        ):
            raise OSError("copy broke")
        self.assertIn("not started", "".join(str(call) for call in stderr.write.call_args_list))

    def test_a_warning_that_cannot_be_written_does_not_hide_the_builds_failure(self):
        """The build breaks, starting the due command breaks, and stderr cannot be written either: the build's own
        exception is still the one raised."""
        self.fig.build_command = Path("figs/build.sh")

        def cannot_start(doc):
            """Starting a build fails, as a thread that cannot be created does."""
            raise RuntimeError("can't start new thread")

        service = self.service(
            git=self.up_to_date_git, start_build=cannot_start, command_due=lambda doc: doc is self.fig
        )
        broken = mock.Mock()
        broken.write.side_effect = OSError("stderr is gone")
        with (
            mock.patch("sys.stderr", broken),
            self.assertRaisesRegex(OSError, "copy broke"),
            service.checkout(),
        ):
            raise OSError("copy broke")
        broken.write.assert_called()

    def kinds(self):
        """The kinds of the logged calls, in order."""
        return [entry[0] for entry in self.log]

    def hold(self, lock, seconds):
        """Hold lock on another thread for `seconds` (as a pull or build in flight does), or until the test ends if that
        is sooner; returns once it is held."""
        held, over = threading.Event(), threading.Event()

        def run():
            """Take the lock, say so, keep it, let it go."""
            with lock:
                held.set()
                over.wait(seconds)

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        self.assertTrue(held.wait(30))
        self.addCleanup(worker.join, 10)
        self.addCleanup(over.set)

    def test_the_round_pulls_before_the_document_is_refreshed(self):
        """Every git call of the round comes before the figure's refresh, which gets what is left of the budget, and
        the round's status is returned."""
        out = self.service().refresh_watched("fig")
        self.assertEqual((out["state"], out["reason"]), ("blocked", "not_git"))
        self.assertEqual(self.log[-1][:2], ("refresh", "fig"))
        self.assertTrue(0 < self.log[-1][2] <= 30.0)
        self.assertTrue(self.log[:-1] and set(self.kinds()[:-1]) == {"git"})

    def test_a_document_with_a_build_command_is_given_the_build_timeout_more(self):
        """The close waits for a figure document's build command until it is neither due nor running: its refresh gets
        the budget plus the build timeout. A figure document without a command gets the budget alone."""
        self.fig.build_command = Path("figs/build.sh")
        self.service(build_timeout=600.0).refresh_watched("fig")
        self.assertTrue(30.0 < self.log[-1][2] <= 630.0, self.log[-1])
        self.fig.build_command = None
        self.log.clear()
        self.service(build_timeout=600.0).refresh_watched("fig")
        self.assertTrue(0 < self.log[-1][2] <= 30.0, self.log[-1])

    def test_a_close_starts_a_due_command_the_round_could_not_start_and_waits_for_it(self):
        """The round finds nothing new, and the start of fig's due command it makes is lost (the document was busy):
        the close starts the command again itself, and fig is refreshed only once it is no longer due."""
        self.fig.build_command = Path("figs/build.sh")
        starts = []

        def start(doc):
            """Log the start; the second start of fig is the one that takes, and its command records its commit."""
            self.log.append(("build", doc.key))
            if doc is self.fig:
                starts.append(doc)

        out = self.service(
            git=self.up_to_date_git, start_build=start, command_due=lambda doc: doc is self.fig and len(starts) < 2
        ).refresh_watched("fig")
        self.assertEqual(out["state"], "updating")
        self.assertEqual([e for e in self.log if e[0] != "git"][-3:-1], [("build", "fig"), ("build", "fig")])
        self.assertEqual(self.log[-1][:2], ("refresh", "fig"))

    def test_a_refused_round_starts_no_command_even_when_it_is_due(self):
        """A round the checkout refuses (here: not a repository) starts no build of fig, due or not; fig is still
        refreshed."""
        self.fig.build_command = Path("figs/build.sh")
        out = self.service(command_due=lambda doc: True).refresh_watched("fig")
        self.assertEqual(out["state"], "blocked")
        self.assertNotIn("build", self.kinds())
        self.assertEqual(self.kinds()[-1], "refresh")

    def test_settle_command_waits_for_the_lock_starts_a_due_command_and_gives_up_in_bounds(self):
        """settle_command: a held lock is waited for before anything starts; a free document whose command is due is
        started until it is not due; a command that stays due is started at most `starts` times; past the deadline
        nothing starts and the answer is False."""
        started = []
        due = {"left": 1}

        def start(doc):
            """Log the start; each start makes the command one start less due."""
            started.append(doc.key)
            due["left"] -= 1

        self.hold(self.fig.lock, 0.2)
        ticks = time.monotonic
        self.assertTrue(settle_command(self.fig, lambda doc: due["left"] > 0, start, ticks() + 5, ticks))
        self.assertEqual(started, ["fig"])
        started.clear()
        self.assertFalse(settle_command(self.fig, lambda doc: True, start, ticks() + 5, ticks, starts=2))
        self.assertEqual(started, ["fig", "fig"])
        started.clear()
        self.hold(self.fig.lock, 1.0)
        self.assertFalse(settle_command(self.fig, lambda doc: True, start, ticks() + 0.1, ticks))
        self.assertEqual(started, [])

    def test_without_git_pull_nothing_is_pulled_and_the_document_is_still_refreshed(self):
        """--git-pull off: no git call at all (the checkout is never touched), and files changed in place still come
        in before the close."""
        out = self.service(enabled=False).refresh_watched("fig")
        self.assertEqual((out, self.kinds()), ({"state": "disabled"}, ["refresh"]))

    def test_an_unknown_document_is_pulled_for_but_refreshed_never(self):
        """A key this instance does not serve refreshes nothing."""
        self.service().refresh_watched("gone")
        self.assertNotIn("refresh", self.kinds())

    def test_a_round_in_flight_is_waited_for_then_the_pull_runs(self):
        """Another round holds the LaTeX document's build lock while it pulls: the close's round waits for it to end,
        then pulls itself (it is not deferred), and only then is the figure refreshed."""
        service = self.service()
        self.hold(self.ms.lock, 0.3)
        out = service.refresh_watched("fig")
        self.assertEqual((out["state"], out["reason"]), ("blocked", "not_git"))
        self.assertIn("git", self.kinds())
        self.assertEqual(self.kinds()[-1], "refresh")

    def test_a_pull_in_flight_without_a_latex_document_is_waited_for_too(self):
        """With only the figure served, the round in flight holds the pull lock: the close's round waits for it."""
        service = self.service()
        self.ms = self.fig  # the document list becomes [fig, fig]: nothing built from source
        self.hold(self.share.lock, 0.3)
        out = service.refresh_watched("fig")
        self.assertEqual(out["state"], "blocked")
        self.assertIn("git", self.kinds())

    def test_a_round_held_up_past_the_budget_gives_up_in_time(self):
        """A LaTeX build that keeps its lock past the budget: the round is deferred when the budget runs out, nothing
        is pulled, and the figure's refresh gets no time left - the whole call ends while the build still goes on, and
        takes the budget once, not twice."""
        service = self.service(budget=0.6)
        self.hold(self.ms.lock, 60.0)

        def close():
            """One close's refresh beside the build."""
            out = service.refresh_watched("fig")
            self.assertTrue(self.ms.lock.locked(), "the close waited for the build to end")
            self.assertEqual(out["state"], "deferred")
            self.assertNotIn("git", self.kinds())
            self.assertLessEqual(self.log[-1][2], 0.05)
            return True

        self.assertLess(least_seconds(close, 0.6 * 2), 0.6 * 2)

    def test_a_git_call_never_outlasts_the_budget(self):
        """A fetch that would hang is given at most what is left of the budget as its timeout, so the round ends in
        time and the figure is still refreshed. The clock is the test's: each git call takes a tenth of a second on it,
        and the fetch all it is given."""
        now = [100.0]

        def slow_git(args, cwd, timeout=30.0):
            """Answer a repository at once; let the fetch run until its timeout and fail."""
            self.log.append(("git", args[2] if args[0] == "-C" else args[0], timeout))
            if "fetch" in args:
                now[0] += timeout
                return None, "", ""
            now[0] += min(timeout, 0.1)
            return 0, "/srv/paper" if "--show-toplevel" in args else "a" * 40, ""

        service = self.service(budget=6.0, git=slow_git, ticks=lambda: now[0])
        out = service.refresh_watched("fig")
        self.assertLessEqual(now[0], 106.001)
        self.assertEqual((out["state"], out["reason"]), ("error", "fetch_timeout"))
        self.assertTrue(all(entry[2] <= 6.0 for entry in self.log if entry[0] == "git"))
        self.assertEqual(self.kinds()[-1], "refresh")

    def test_a_merge_that_outlasts_the_budget_does_not_keep_the_close_waiting(self):
        """The checkout is still being written when the budget runs out: the close goes on at once, with nothing said
        of the figure it shows, and git is not stopped. When the merge ends its round ends as any other: the pull
        counts for a rebuild right after it, the build it calls for starts, and the status names the new commit."""
        merging, written, merged = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(written.set)

        def slow_merge(args, cwd, timeout=30.0):
            """Answer as up_to_date_git does, with a merge that lasts until `written` or its time is up, sets `merged` and
            moves HEAD to bbbb... when it ends."""
            if "merge" in args:
                merging.set()
                in_time = written.wait(timeout)
                merged.set()
                if not in_time:
                    return None, "", ""
            elif written.is_set() and "HEAD" in args:
                return 0, "b" * 40, ""
            return self.up_to_date_git(args, cwd, timeout)

        service = self.service(budget=0.6, git=slow_merge, publication="current")
        out = service.refresh_watched("fig")
        self.assertFalse(merged.is_set(), "the close waited for the merge to end")
        self.assertTrue(merging.is_set())
        self.assertEqual(out["publication"], "unknown")
        self.assertNotIn("build", self.kinds())
        written.set()
        until = time.monotonic() + 10
        while "build" not in self.kinds() and time.monotonic() < until:
            time.sleep(0.01)
        self.assertIn(("build", "ms"), self.log)
        self.assertEqual(self.share.fresh(), Pulled("a" * 40, "b" * 40))
        self.assertEqual(service.status()["head_after"], "b" * 40)

    def test_a_round_that_breaks_after_the_close_went_on_is_reported(self):
        """What a round raises when nobody waits for it any more is printed on stderr, once, and its locks are free."""
        merging, written = threading.Event(), threading.Event()
        self.addCleanup(written.set)

        def breaking(args, cwd, timeout=30.0):
            """Answer as up_to_date_git does, with a merge that raises once `written` is set."""
            if "merge" in args:
                merging.set()
                written.wait(timeout)
                raise RuntimeError("the runner broke")
            return self.up_to_date_git(args, cwd, timeout)

        service = self.service(budget=0.3, git=breaking)
        with contextlib.redirect_stderr(io.StringIO()) as said:
            service.refresh_watched("fig")
            self.assertTrue(merging.is_set())
            written.set()
            until = time.monotonic() + 10
            while "the runner broke" not in said.getvalue() and time.monotonic() < until:
                time.sleep(0.01)
        self.assertEqual(said.getvalue().count("RuntimeError: the runner broke"), 1)
        self.assertFalse(self.share.lock.locked() or self.ms.lock.locked())

    def test_a_rebuild_pulls_itself_after_a_close_ran_out_of_time(self):
        """A close whose budget ends in its pull says nothing about the checkout: a LaTeX rebuild right after it pulls
        and gets the answer of its own pull - after a fetch that was cut off, and after a pull that had no time to
        ask git anything (which reads as not_git)."""

        def cut_off_git(args, cwd, timeout=30.0):
            """Answer as up_to_date_git does, except that the close's fetch runs out of time."""
            answer = self.up_to_date_git(args, cwd, timeout)
            closing = not any(entry[0] == "refresh" for entry in self.log)
            return (None, "", "") if closing and "fetch" in args else answer

        for budget, reason in ((30.0, "fetch_timeout"), (0.0, "not_git")):
            with self.subTest(reason=reason):
                self.log.clear()
                service = self.service(budget=budget, git=cut_off_git)
                self.assertEqual(service.refresh_watched("fig")["reason"], reason)
                with service.checkout() as record:
                    self.assertEqual((record["state"], "shared" in record), ("up_to_date", False))

    def test_a_rebuild_shares_the_pull_of_a_close_that_went_through(self):
        """A close whose pull went through in time spares a LaTeX rebuild right after it a second one."""
        service = self.service(git=self.up_to_date_git)
        service.refresh_watched("fig")
        with service.checkout() as record:
            self.assertEqual((record["state"], record.get("shared")), ("up_to_date", True))


class FigureCloseThroughTheServer(AccessBase):
    """POST /api/pins/{id}/close through the handler, with --git-pull, on a figure set whose upstream holds a merged
    re-render: what the checkout and the screen hold when the close's notice is emitted."""

    def setUp(self):
        """The manuscript and its figure set committed in a checkout tracking origin (FigureRepo), served as ms and fig
        with --git-pull, fig imported once (v1), a person's pin on the July cell's lines, and a re-render (v2) merged
        upstream; emitted notices are logged with the checkout's HEAD and the page folder on screen at that moment."""
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git not available")
        root = Path(self.tmp.name)
        fake_poppler(self, root)
        self.repo = FigureRepo(self.src, root)
        set_config(git_pull=True)
        docs = make_figure_set_docs(self.src, ps.APP.C.paths, ["ms=본문:main.tex", FIGURE_SPEC])
        ps.APP.set_docs(docs)
        self.addCleanup(ps.APP.set_docs, None)
        self.fig = docs[1]
        # A fast-forward rebuilds the LaTeX document in the background: stand in for latexmk, and let that build end
        # before the folders go.
        no_latex = mock.patch.object(ps.APP.build_requests, "compile", return_value=BuildAborted("crashed", "no TeX"))
        no_latex.start()
        self.addCleanup(no_latex.stop)
        self.addCleanup(self.builds_done, docs)
        self.assertIsInstance(ps.APP.build_requests.init_doc(self.fig, no_build=True, wait=True), BuildOk)
        self.first = cur_pages(self.fig).name
        script = self.src / "figs" / "src" / "B2_calendar.py"
        self.pid = add_pin(
            {"doc": "fig", "file": str(script), "lo": 88, "hi": 95, "page": 1, "note": "7월 칸 글자 키우기"},
            dict(ALICE_ACTOR),
        ).record["id"]
        self.before = self.repo.head()
        self.merged = self.repo.publish(minimal_pdf("fig v2"), "Enlarge the July cell")
        self.seen = []
        emit = ps.APP.emit_events  # the pin capability's notice delivery (PinCommands.emit_events)

        def at_emit(events):
            """Log what is on disk when the notices go out, then emit them."""
            self.seen.append(([e["type"] for e in events if e], self.repo.head(), cur_pages(self.fig).name))
            return emit(events)

        patcher = mock.patch.object(ps.APP, "emit_events", side_effect=at_emit)
        patcher.start()
        self.addCleanup(patcher.stop)

    def close(self, body, headers=None):
        """POST the close of the pin with body, as the loopback agent or as headers' person; the parsed answer."""
        code, answer = self.call("POST", "/api/pins/%d/close" % self.pid, body, headers=headers)
        self.assertEqual(code, 200, answer)
        return answer

    def test_an_agents_close_with_a_reference_shows_the_merged_figure_before_its_notice(self):
        """When review_requested is emitted the checkout is at the merged commit and the screen at a new build holding
        the merged PDF: the pull and the import came first."""
        answer = self.close({"reply": "키웠습니다", "ref": "PR #3 (%s)" % self.merged[:7]})
        self.assertEqual(answer["state"], "review")
        self.assertEqual(answer.get("publication"), "current")
        self.assertEqual(len(self.seen), 1)
        types, head, pages = self.seen[0]
        self.assertEqual((types, head), (["review_requested"], self.merged))
        self.assertNotEqual(pages, self.first)
        self.assertEqual((self.fig.dir / pages / "figures.pdf").read_bytes(), minimal_pdf("fig v2"))

    def test_closes_that_announce_nothing_or_name_no_change_never_pull(self):
        """A person's own close (done, no notice to wait for) and an agent's close without a reference leave the
        checkout and the screen as they were."""
        for name, body, headers in (
            ("a person's close", {"ref": "PR #3"}, ALICE),
            ("no reference", {"reply": "done"}, None),
        ):
            with self.subTest(name):
                self.assertNotIn("publication", self.close(body, headers))
                self.assertEqual((self.repo.head(), cur_pages(self.fig).name), (self.before, self.first))
                ps.APP.pin_lifecycle.reopen_pin(self.pid, self.reopen_authority())

    def test_two_simultaneous_agent_closes_both_announce_the_merged_figure(self):
        """Two agents close two figure pins at the same moment, on an instance that also serves a LaTeX document: the
        close that finds the other's pull in flight waits for it and its import, so both notices go out with the
        checkout at the merged commit and the merged PDF on screen."""
        script = self.src / "figs" / "src" / "B2_calendar.py"
        second = add_pin(
            {"doc": "fig", "file": str(script), "lo": 12, "hi": 20, "page": 1, "note": "제목 줄이기"},
            dict(ALICE_ACTOR),
        ).record["id"]
        start, answers = threading.Barrier(2), {}

        def close(pid):
            """Close pin pid as the loopback agent with a reference, once both threads are ready."""
            start.wait(5)
            answers[pid] = self.call("POST", "/api/pins/%d/close" % pid, {"ref": "PR #3 (%s)" % self.merged[:7]})

        workers = [threading.Thread(target=close, args=(pid,)) for pid in (self.pid, second)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(60)
        self.assertEqual(sorted((code, body["state"]) for code, body in answers.values()), [(200, "review")] * 2)
        notices = [(head, pages) for types, head, pages in self.seen if types == ["review_requested"]]
        self.assertEqual(len(notices), 2)
        for head, pages in notices:
            self.assertEqual(head, self.merged)
            self.assertEqual((self.fig.dir / pages / "figures.pdf").read_bytes(), minimal_pdf("fig v2"))

    def test_a_refresh_that_fails_still_closes_and_announces(self):
        """A pull or import that raises (a full disk) is logged once to stderr and the close goes on: 200, the pin
        awaits review and its notice goes out."""
        err = io.StringIO()
        with (
            mock.patch.object(ps.APP.sync_service, "refresh_watched", side_effect=OSError("No space left on device")),
            contextlib.redirect_stderr(err),
        ):
            answer = self.close({"ref": "PR #3 (%s)" % self.merged[:7]})
        self.assertEqual(answer["state"], "review")
        self.assertEqual(answer.get("publication"), "unknown")
        self.assertEqual([types for types, _, _ in self.seen], [["review_requested"]])
        self.assertEqual(err.getvalue().count("OSError: No space left on device"), 1)

    def test_a_refresh_held_up_past_its_budget_still_closes_within_it(self):
        """With the LaTeX document building and the figure importing for longer than the refresh budget (1 s here),
        the close answers when that is over, while both still go on, unpulled, and is announced; the watch catches up
        later."""
        context = ps.APP.sync_service.context
        mock.patch.object(
            ps.APP.sync_service, "context", lambda: dataclasses.replace(context(), refresh_budget=1.0)
        ).start()
        self.addCleanup(mock.patch.stopall)
        held, done = threading.Event(), threading.Event()

        def busy():
            """Hold both documents' build locks until the test is over."""
            with ps.APP.docs[0].lock, self.fig.lock:
                held.set()
                done.wait(30)

        worker = threading.Thread(target=busy, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 30)
        self.addCleanup(done.set)
        self.assertTrue(held.wait(30))

        def close():
            """Close the pin beside the two builds, open again after a run before."""
            if self.seen:
                ps.APP.pin_lifecycle.reopen_pin(self.pid, self.reopen_authority())
                self.seen.clear()
            answer = self.close({"ref": "PR #3 (%s)" % self.merged[:7]})
            self.assertTrue(self.fig.lock.locked(), "the close waited for the builds to end")
            self.assertEqual(answer["state"], "review")
            self.assertEqual(answer.get("publication"), "unknown")
            self.assertEqual(self.seen, [(["review_requested"], self.before, self.first)])
            return True

        self.assertLess(least_seconds(close, 1.0 * 2), 1.0 * 2)

    def test_without_git_pull_a_close_never_pulls(self):
        """--git-pull off: the agent's close with a reference leaves the checkout at its commit (Limn moves a checkout
        only when the instance pulls). The local pair is current even though the named commit is still upstream."""
        set_config(git_pull=False)
        answer = self.close({"ref": "PR #3 (%s)" % self.merged[:7]})
        self.assertEqual(answer.get("publication"), "current")
        self.assertEqual((self.repo.head(), cur_pages(self.fig).name), (self.before, self.first))

    def test_a_mismatched_local_pair_still_closes_into_review_with_publication_pending(self):
        """A producer has replaced only the PDF. The close reports the gap and keeps serving the last good build."""
        set_config(git_pull=False)
        (self.fig.src / "figures.pdf").write_bytes(minimal_pdf("fig v2"))
        answer = self.close({"ref": "PR #3"})
        self.assertEqual((answer["state"], answer.get("publication")), ("review", "pending"))
        self.assertEqual((cur_pages(self.fig) / self.fig.pdf_name).read_bytes(), minimal_pdf("fig v1"))

    def builds_done(self, docs):
        """Wait until no build of docs is running (each build lock comes free within 30 s)."""
        for doc in docs:
            self.assertTrue(doc.lock.acquire(timeout=30), doc.key)
            doc.lock.release()

    def reopen_authority(self):
        """An authority for the loopback agent to reopen the pin, so the next subtest closes an open pin again."""
        return post_authority(ps.APP.pin_lifecycle.context().store, dict(LOCAL_ACTOR), "reopen", self.pid)


# The build command of CommandCloseThroughTheServer's figure set: a render that takes a moment, then the staged pair
# under src/ copied to where the map is registered - the outputs are not committed, as in many figure repositories.
SLOW_RENDER = "#!/bin/sh\nsleep 0.5\ncp src/next.pdf figures.pdf && cp src/next.limnmap.json figures.limnmap.json\n"


class CommandCloseThroughTheServer(AccessBase):
    """POST /api/pins/{id}/close through the handler, with --git-pull, on a figure set with a build command whose
    outputs are not committed (docs/adr/0059-figure-document-builds.md D4): the merged change brings only the figure's
    source, and the close waits until the command has run and its render is on screen before it is announced."""

    def setUp(self):
        """FigureRepo's checkout with figs/build.sh (SLOW_RENDER) and the staged pair committed and figures.pdf with its
        map ignored, served as ms and fig with --git-pull, fig given the command and imported once (v1), a person's pin,
        and a change of the staged source to v2 merged upstream; emitted notices are logged with the checkout's HEAD
        and the PDF on screen at that moment."""
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git not available")
        root = Path(self.tmp.name)
        fake_poppler(self, root)
        self.repo = FigureRepo(self.src, root)
        figs = self.src / "figs"
        (figs / "build.sh").write_text(SLOW_RENDER, encoding="utf-8")
        (figs / "build.sh").chmod(0o755)
        self.stage(self.src, minimal_pdf("fig v1"))
        (figs / ".gitignore").write_text("/figures.pdf\n/figures.limnmap.json\n", encoding="utf-8")
        self.repo.git(self.src, "rm", "--quiet", "--cached", "figs/figures.pdf", "figs/figures.limnmap.json")
        self.repo.git(self.src, "add", ".")
        self.repo.git(self.src, "commit", "--quiet", "-m", "Render the figures on the server")
        self.repo.git(self.src, "push", "--quiet")
        self.repo.git(self.repo.upstream, "pull", "--quiet")
        set_config(git_pull=True)
        docs = make_figure_set_docs(self.src, ps.APP.C.paths, ["ms=본문:main.tex", FIGURE_SPEC])
        docs[1].build_command = Path("figs/build.sh")
        ps.APP.set_docs(docs)
        self.addCleanup(ps.APP.set_docs, None)
        self.fig = docs[1]
        no_latex = mock.patch.object(ps.APP.build_requests, "compile", return_value=BuildAborted("crashed", "no TeX"))
        no_latex.start()
        self.addCleanup(no_latex.stop)
        self.addCleanup(self.builds_done, docs)
        self.assertIsInstance(ps.APP.build_requests.init_doc(self.fig, no_build=True, wait=True), BuildOk)
        script = figs / "src" / "B2_calendar.py"
        self.pid = add_pin(
            {"doc": "fig", "file": str(script), "lo": 88, "hi": 95, "page": 1, "note": "7월 칸 글자 키우기"},
            dict(ALICE_ACTOR),
        ).record["id"]
        self.stage(self.repo.upstream, minimal_pdf("fig v2"))
        self.repo.git(self.repo.upstream, "commit", "--quiet", "-am", "Enlarge the July cell")
        self.repo.git(self.repo.upstream, "push", "--quiet")
        self.merged = self.repo.git(self.repo.upstream, "rev-parse", "HEAD")
        self.seen = []
        emit = ps.APP.emit_events

        def at_emit(events):
            """Log what is on disk when the notices go out, then emit them."""
            on_screen = (cur_pages(self.fig) / "figures.pdf").read_bytes()
            self.seen.append(([e["type"] for e in events if e], self.repo.head(), on_screen))
            return emit(events)

        patcher = mock.patch.object(ps.APP, "emit_events", side_effect=at_emit)
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def stage(where, pdf):
        """The figure source in the checkout at `where`: figs/src/next.pdf and its map, which the command copies."""
        fmap = FigureRepo.render(where, pdf)
        staged = where / "figs" / "src"
        (staged / "next.pdf").write_bytes(pdf)
        (staged / "next.limnmap.json").write_bytes((where / "figs" / "figures.limnmap.json").read_bytes())
        return fmap

    def test_an_agents_close_with_a_reference_waits_for_the_command_and_its_import(self):
        """When review_requested is emitted the checkout is at the merged commit and the screen holds the render the
        command made from it; the build is recorded with the merged commit as its head."""
        code, answer = self.call("POST", "/api/pins/%d/close" % self.pid, {"reply": "키웠습니다", "ref": "PR #3"})
        self.assertEqual((code, answer["state"]), (200, "review"), answer)
        self.assertEqual(answer.get("publication"), "current")
        self.assertEqual(self.seen, [(["review_requested"], self.merged, minimal_pdf("fig v2"))])
        self.assertEqual((self.fig.dir / "head.txt").read_text(encoding="utf-8"), self.merged[:7])

    def close(self):
        """Close the person's pin as an agent, with a reference; the close is answered 200 and awaits review."""
        code, answer = self.call("POST", "/api/pins/%d/close" % self.pid, {"reply": "키웠습니다", "ref": "PR #3"})
        self.assertEqual((code, answer["state"]), (200, "review"), answer)

    def test_a_latex_rebuilds_pull_starts_the_figure_command(self):
        """A LaTeX rebuild's pull (the sync service's checkout) fast-forwards the figure's source: the figure command
        it left due is started at once, its render reaches the screen, and the command is no longer due."""
        self.assertEqual(pulled(ps.APP.sync_service)["state"], "ok")
        self.builds_done([self.fig])
        self.assertEqual((cur_pages(self.fig) / "figures.pdf").read_bytes(), minimal_pdf("fig v2"))
        self.assertEqual((self.fig.dir / "head.txt").read_text(encoding="utf-8"), self.merged[:7])
        self.assertFalse(ps.APP.build_requests.command_due(self.fig))

    def test_a_close_after_a_latex_pull_that_could_not_start_the_command_waits_for_it(self):
        """The LaTeX rebuild's pull lands while the figure document is busy, so the command it left due does not start;
        the close's round then finds nothing new to pull, yet runs the due command and waits for its render."""
        with self.fig.lock:
            self.assertEqual(pulled(ps.APP.sync_service)["state"], "ok")
        self.assertEqual(self.repo.head(), self.merged)
        self.close()
        self.assertEqual(self.seen, [(["review_requested"], self.merged, minimal_pdf("fig v2"))])

    def test_a_close_between_the_rounds_fast_forward_and_its_build_start_waits_for_the_command(self):
        """The periodic round fast-forwarded and let the locks go but has not started the figure command yet when the
        close comes: the close starts the due command itself and waits for its render before it is announced."""
        real = ps.APP.build_requests.build_async
        reached, go = threading.Event(), threading.Event()

        def held_back(doc, force=False):
            """The periodic round's first start of fig waits until the close is done; every other start goes through."""
            if doc is self.fig and not reached.is_set():
                reached.set()
                go.wait(30)
            return real(doc, force)

        patcher = mock.patch.object(ps.APP.build_requests, "build_async", side_effect=held_back)
        patcher.start()
        self.addCleanup(patcher.stop)
        periodic = threading.Thread(target=ps.APP.sync_service.once, daemon=True)
        periodic.start()
        self.addCleanup(periodic.join, 30)
        self.addCleanup(go.set)
        self.assertTrue(reached.wait(10))
        self.assertEqual(self.repo.head(), self.merged)
        self.close()
        self.assertEqual(self.seen, [(["review_requested"], self.merged, minimal_pdf("fig v2"))])

    def cut_short(self):
        """What a run of the command for the merged commit leaves when the server stops in the middle of it (a restart,
        an update): the checkout fast-forwarded, as the round that started the run did, and nothing recorded for that
        commit - the command records the commit it ran for only once the run is over - while the build history still
        holds v1's success and v1 is on screen."""
        self.repo.git(self.src, "pull", "--quiet", "--ff-only")
        self.assertEqual(self.repo.head(), self.merged)
        self.assertNotEqual(self.ran_for(), self.merged[:7])
        self.assertEqual(state_snapshot(self.fig)["state"], "ok")
        self.assertEqual((cur_pages(self.fig) / "figures.pdf").read_bytes(), minimal_pdf("fig v1"))

    def ran_for(self):
        """The short commit the figure's command last ran for, or None before any run finished."""
        record = figure.command_record(self.fig)
        return record and record[0]

    def assert_ran_for_the_merged_commit(self):
        """The command ran for the merged commit: its render is on screen, the build's head and the command's recorded
        commit are the merged one."""
        self.assertEqual((cur_pages(self.fig) / "figures.pdf").read_bytes(), minimal_pdf("fig v2"))
        self.assertEqual((self.fig.dir / "head.txt").read_text(encoding="utf-8"), self.merged[:7])
        self.assertEqual(self.ran_for(), self.merged[:7])

    def test_after_a_run_cut_short_a_no_build_startup_runs_the_command(self):
        """The server comes back with --no-build after a run was cut short: the command is still due, so startup runs it
        and imports its render."""
        self.cut_short()
        self.assertIsInstance(ps.APP.build_requests.init_doc(self.fig, no_build=True, wait=True), BuildOk)
        self.assert_ran_for_the_merged_commit()

    def test_after_a_run_cut_short_the_next_round_runs_the_command_with_nothing_new_to_pull(self):
        """The next periodic round after a run was cut short finds nothing new to pull (the checkout is already at the
        merged commit), yet starts the command that is still due."""
        self.cut_short()
        out = ps.APP.sync_service.once()
        self.assertEqual((out["state"], out["head_before"] == out["head_after"]), ("updating", True))
        self.builds_done([self.fig])
        self.assert_ran_for_the_merged_commit()

    def test_a_figure_run_a_latex_pull_overtakes_is_not_published_and_runs_again(self):
        """The checkout is at the merged commit and the figure command runs for it; it has read its inputs when a LaTeX
        rebuild's pull fast-forwards to a newer commit. That run's render is not published - a pin would read the newer
        commit's script lines against it: the build fails as superseded, the screen keeps v1 and the watch does not take
        the pair either. The command is due for the newer commit, and the next round runs it and imports its render."""
        marks = tempfile.TemporaryDirectory()  # its own, so the run's wait outlives tearDown's removal of self.tmp
        self.addCleanup(marks.cleanup)
        root = Path(marks.name)
        self.stage(self.repo.upstream, minimal_pdf("fig v3"))
        self.repo.git(self.repo.upstream, "commit", "--quiet", "-am", "Recolour the legend")
        self.repo.git(self.repo.upstream, "push", "--quiet")
        newer = self.repo.git(self.repo.upstream, "rev-parse", "HEAD")
        self.repo.git(self.src, "fetch", "--quiet")
        self.repo.git(self.src, "merge", "--quiet", "--ff-only", self.merged)
        script = self.src / "figs" / "render_then_wait.sh"  # untracked: the tree stays clean for the pulls
        script.write_text(
            "#!/bin/sh\ncp src/next.pdf figures.pdf && cp src/next.limnmap.json figures.limnmap.json\n"
            "touch %s\nwhile [ ! -e %s ]; do sleep 0.02; done\n" % (root / "copied", root / "go"),
            encoding="utf-8",
        )
        script.chmod(0o755)
        self.fig.build_command = Path("figs/render_then_wait.sh")
        go = root / "go"
        self.addCleanup(self.builds_done, [self.fig])
        self.addCleanup(go.touch)
        self.assertIsInstance(ps.APP.build_requests.build_async(self.fig), BuildStarted)
        deadline = time.monotonic() + 10
        while not (root / "copied").exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(pulled(ps.APP.sync_service)["state"], "ok")
        self.assertEqual(self.repo.head(), newer)
        go.touch()
        self.builds_done([self.fig])
        self.assertEqual(state_snapshot(self.fig)["state"], "fail")
        self.assertEqual((cur_pages(self.fig) / "figures.pdf").read_bytes(), minimal_pdf("fig v1"))
        self.assertNotIn((self.fig.dir / "head.txt").read_text(encoding="utf-8"), (self.merged[:7], newer[:7]))
        self.assertTrue(ps.APP.build_requests.command_due(self.fig))
        self.assertFalse(ps.APP.build_requests.refresh_watched(self.fig))
        self.assertEqual(ps.APP.sync_service.once()["state"], "updating")
        self.builds_done([self.fig])
        self.assertEqual((cur_pages(self.fig) / "figures.pdf").read_bytes(), minimal_pdf("fig v3"))
        self.assertEqual((self.fig.dir / "head.txt").read_text(encoding="utf-8"), newer[:7])

    def builds_done(self, docs):
        """Wait until no build of docs is running (each build lock comes free within 30 s)."""
        for doc in docs:
            self.assertTrue(doc.lock.acquire(timeout=30), doc.key)
            doc.lock.release()
